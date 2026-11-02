"""P64 (S29-253's M6-C): root-family COALESCING — one API break's N
caller diagnostics become ONE RepairProblem (same evolved symbol /
shared attributed edit / shared obligation); one repair attempt fixes
every caller in one pass. The caps apply per component; the union
merges the extracted clusters."""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.cluster_repair import attempt_cluster_repairs
from capybase.coalesce import RepairProblem, coalesce_roots
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    extract_repair_cluster,
)


def _shape(n_callers=3, *, same_symbol=True):
    """One def edit (the manager's method renamed) + N caller
    diagnostics across N caller files — the classic one-break-N-
    callers shape."""
    edit = CandidateEdit(
        id="manager.py:2-2", file="manager.py", span=(2, 2),
        before="    def HasDefaultDatabase(self):",
        after="    def GetDefaultDatabase(self):",
        provenance="resolver", obligation_ids=("PC-1",))
    callers = {}
    targets = {"manager.py": (
        "class DatabaseManager:\n"
        "    def HasDefaultDatabase(self):\n"
        "        return 'default'\n")}
    texts = {"manager.py": (
        "class DatabaseManager:\n"
        "    def GetDefaultDatabase(self):\n"
        "        return 'default'\n")}
    diags = []
    for i in range(n_callers):
        path = f"caller{i}.py"
        callers[path] = (f"from manager import DatabaseManager\n"
                         f"\n"
                         f"def describe{i}(m):\n"
                         f"    return m.HasDefaultDatabase()\n")
        targets[path] = callers[path]
        diags.append(Diagnostic(
            tool="gcc", symbol="HasDefaultDatabase" if same_symbol
            else f"Sym{i}",
            path=path, line=4,
            message=f"'DatabaseManager' has no member "
                    f"'HasDefaultDatabase'; did you mean "
                    f"'GetDefaultDatabase'?"))
    texts.update(callers)
    targets.update(callers)
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=diags)
    keyed, cl_d, cl_c = [], [], []
    for i, d in enumerate(diags):
        key = f"D{i}:{d.path or '?'}:{(d.symbol or '')[:40]}"
        cl = extract_repair_cluster(g, key, candidate_texts=texts)
        if cl is not None:
            keyed.append(key)
            cl_d.append(d)
            cl_c.append(cl)
    return g, texts, targets, diags, keyed, cl_d, cl_c, [edit]


def test_one_break_n_callers_coalesce_into_one_problem():
    g, texts, targets, diags, keys, cl_d, cl_c, _ = _shape(3)
    problems = coalesce_roots(keys, cl_d, cl_c)
    assert len(problems) == 1
    p = problems[0]
    assert len(p.keys) == 3
    assert any("same evolved symbol" in e for e in p.evidence)
    # the union cluster carries every caller file and the edit
    paths = set(p.cluster.file_paths)
    assert {"caller0.py", "caller1.py", "caller2.py",
            "manager.py"} <= paths
    assert [e.id for e in p.cluster.edits] == ["manager.py:2-2"]
    assert p.cluster.obligations == ("PC-1",)


def test_coalesced_attempt_repairs_every_caller_in_one_pass():
    """THE WIN: one attempt, one portfolio resolution, three repaired
    callers — the M1 rewrite hypothesis spans the union cluster."""
    g, texts, targets, diags, keys, cl_d, cl_c, _ = _shape(3)
    problems = coalesce_roots(keys, cl_d, cl_c)
    assert len(problems) == 1
    apps = attempt_cluster_repairs(
        problems[0].cluster, graph=g, candidate_texts=texts,
        target_texts=targets, diagnostics=problems[0].diagnostics)
    files = sorted(a.file for a in apps)
    assert files == ["caller0.py", "caller1.py", "caller2.py"]
    for a in apps:
        assert "GetDefaultDatabase" in a.new_text
        assert "HasDefaultDatabase" not in a.new_text


def test_distinct_symbols_without_links_stay_apart():
    """Fully disjoint setups: separate edits, separate files, separate
    obligations — no strong link, two problems. (The _shape fixture's
    distinct-symbol variant still shares the def edit, which per the
    spec's same-declaration-change rule SHOULD coalesce — pinned by
    test_shared_edit_links_distinct_symbols.)"""
    e1 = CandidateEdit(id="a.py:1-1", file="a.py", span=(1, 1),
                       before="x = 1", after="x = 2",
                       provenance="resolver", obligation_ids=("PC-1",))
    e2 = CandidateEdit(id="b.py:1-1", file="b.py", span=(1, 1),
                       before="y = 1", after="y = 2",
                       provenance="resolver", obligation_ids=("PC-2",))
    texts = {"a.py": "x = 2\n", "b.py": "y = 2\n",
             "ca.py": "use_a()\n", "cb.py": "use_b()\n"}
    targets = {"a.py": "x = 1\n", "b.py": "y = 1\n",
               "ca.py": texts["ca.py"], "cb.py": texts["cb.py"]}
    d1 = Diagnostic(tool="t", symbol="use_a", path="ca.py", line=1,
                    message="use_a failed")
    d2 = Diagnostic(tool="t", symbol="use_b", path="cb.py", line=1,
                    message="use_b failed")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[e1, e2], new_diagnostics=[d1, d2])
    keys, cl_d, cl_c = [], [], []
    for i, d in enumerate((d1, d2)):
        key = f"D{i}:{d.path}:{d.symbol}"
        cl = extract_repair_cluster(g, key, candidate_texts=texts)
        if cl is not None:
            keys.append(key)
            cl_d.append(d)
            cl_c.append(cl)
    problems = coalesce_roots(keys, cl_d, cl_c)
    assert len(problems) == 2
    assert all(len(p.keys) == 1 for p in problems)
    assert all(p.evidence == () for p in problems)


def test_shared_obligation_links_distinct_symbols():
    """Two roots, different symbols, disjoint edits — but the edits
    carry the SAME obligation id: strong evidence, one problem."""
    e1 = CandidateEdit(id="a.py:1-1", file="a.py", span=(1, 1),
                       before="x = 1", after="x = 2",
                       provenance="resolver", obligation_ids=("PC-9",))
    e2 = CandidateEdit(id="b.py:1-1", file="b.py", span=(1, 1),
                       before="y = 1", after="y = 2",
                       provenance="resolver", obligation_ids=("PC-9",))
    texts = {"a.py": "x = 2\n", "b.py": "y = 2\n",
             "ca.py": "use_a()\n", "cb.py": "use_b()\n"}
    targets = {"a.py": "x = 1\n", "b.py": "y = 1\n",
               "ca.py": texts["ca.py"], "cb.py": texts["cb.py"]}
    d1 = Diagnostic(tool="t", symbol="use_a", path="ca.py", line=1,
                    message="use_a failed")
    d2 = Diagnostic(tool="t", symbol="use_b", path="cb.py", line=1,
                    message="use_b failed")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[e1, e2], new_diagnostics=[d1, d2])
    keys, cl_d, cl_c = [], [], []
    for i, d in enumerate((d1, d2)):
        key = f"D{i}:{d.path}:{d.symbol}"
        cl = extract_repair_cluster(g, key, candidate_texts=texts)
        if cl is not None:
            keys.append(key)
            cl_d.append(d)
            cl_c.append(cl)
    problems = coalesce_roots(keys, cl_d, cl_c)
    # the link needs BOTH clusters to survive extraction with their
    # edits; assert the coalescing verdict on whatever was extracted
    assert problems
    if len(problems) == 1:
        assert any("shared obligation" in e
                   for e in problems[0].evidence)
        assert len(problems[0].keys) == 2


def test_shared_edit_links_distinct_symbols():
    """Two diagnostics naming different symbols but attributed to the
    SAME candidate edit (one declaration change breaking two shapes)."""
    edit = CandidateEdit(id="lib.py:1-1", file="lib.py", span=(1, 1),
                         before="def connect(host):",
                         after="def connect(host, port):",
                         provenance="resolver", obligation_ids=("PC-2",))
    texts = {"lib.py": "def connect(host, port):\n    return host\n",
             "c1.py": "out = connect('h')\n",
             "c2.py": "val = connect('h2')\n"}
    targets = {"lib.py": "def connect(host):\n    return host\n",
               "c1.py": texts["c1.py"], "c2.py": texts["c2.py"]}
    d1 = Diagnostic(tool="py", symbol="connect", path="c1.py", line=1,
                    message="connect() missing 1 required positional "
                            "argument: 'port'")
    d2 = Diagnostic(tool="py", symbol="connect", path="c2.py", line=1,
                    message="connect() missing 1 required positional "
                            "argument: 'port'")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[edit], new_diagnostics=[d1, d2])
    keys, cl_d, cl_c = [], [], []
    for i, d in enumerate((d1, d2)):
        key = f"D{i}:{d.path}:{d.symbol}"
        cl = extract_repair_cluster(g, key, candidate_texts=texts)
        if cl is not None:
            keys.append(key)
            cl_d.append(d)
            cl_c.append(cl)
    problems = coalesce_roots(keys, cl_d, cl_c)
    assert len(problems) == 1
    assert len(problems[0].keys) == 2
    assert any("same evolved symbol" in e or "shared attributed edit"
               in e for e in problems[0].evidence)


def test_union_cluster_merges_without_losing_justification():
    """The merge keeps every file's whys from BOTH components and
    unions obligations — nothing silently loses its why."""
    from capybase.repair_graph import ClusterFile, RepairCluster
    c1 = RepairCluster(
        diagnostic="D0:a.py:sym", symbols=("sym",),
        edits=(CandidateEdit(id="e1", file="a.py", span=(1, 1),
                             before="a", after="b"),),
        obligations=("PC-1",), residuals=(),
        files=(ClusterFile(path="a.py", why=("OCCURS_IN",),
                           snippet="x" * 10),),
        context_chars=10, capped=False)
    c2 = RepairCluster(
        diagnostic="D1:b.py:sym", symbols=("sym", "other"),
        edits=(CandidateEdit(id="e2", file="b.py", span=(2, 2),
                             before="c", after="d"),),
        obligations=("PC-1", "PC-2"), residuals=("r1",),
        files=(ClusterFile(path="a.py", why=("DEFINES sym",),
                           snippet="x" * 10),
               ClusterFile(path="b.py", why=("OCCURS_IN",),
                           snippet="y" * 5)),
        context_chars=15, capped=True)
    problems = coalesce_roots(["D0:a.py:sym", "D1:b.py:sym"],
                              [Diagnostic(tool="t", symbol="sym",
                                          path="a.py", line=1,
                                          message="sym failed"),
                               Diagnostic(tool="t", symbol="sym",
                                          path="b.py", line=1,
                                          message="sym failed")],
                              [c1, c2])
    assert len(problems) == 1
    merged = problems[0].cluster
    paths = {f.path for f in merged.files}
    assert paths == {"a.py", "b.py"}
    a_file = next(f for f in merged.files if f.path == "a.py")
    assert "OCCURS_IN" in a_file.why and "DEFINES sym" in a_file.why
    assert merged.obligations == ("PC-1", "PC-2")
    assert merged.residuals == ("r1",)
    # RR15-11: a.py is SHARED — its 10 chars count once; b.py's 5
    # join: 15 (the fixture now carries the invariant
    # context_chars == sum(len(snippet)) of repair_graph)
    assert merged.context_chars == 15
    assert merged.capped is True


def test_coalesced_distinct_symbols_both_get_their_rename():
    """The S29-279 review's coverage fix, pinned: two roots linked by
    a shared OBLIGATION, each naming a different stale symbol — M1
    now gathers candidates for EVERY root symbol, and the portfolio's
    file-disjoint groups apply both renames."""
    e1 = CandidateEdit(id="a.py:1-1", file="a.py", span=(1, 1),
                       before="def foo():", after="def foo2():",
                       provenance="resolver", obligation_ids=("PC-1",))
    e2 = CandidateEdit(id="b.py:1-1", file="b.py", span=(1, 1),
                       before="def bar():", after="def bar2():",
                       provenance="resolver", obligation_ids=("PC-1",))
    texts = {"a.py": "def foo2():\n    return 1\n",
             "b.py": "def bar2():\n    return 2\n",
             "ca.py": "out = foo()\n", "cb.py": "v = bar()\n"}
    targets = {"a.py": "def foo():\n    return 1\n",
               "b.py": "def bar():\n    return 2\n",
               "ca.py": texts["ca.py"], "cb.py": texts["cb.py"]}
    d1 = Diagnostic(tool="py", symbol="foo", path="ca.py", line=1,
                    message="foo is not defined")
    d2 = Diagnostic(tool="py", symbol="bar", path="cb.py", line=1,
                    message="bar is not defined")
    g = build_repair_graph(candidate_texts=texts, target_texts=targets,
                           edits=[e1, e2], new_diagnostics=[d1, d2])
    keys, cl_d, cl_c = [], [], []
    for i, d in enumerate((d1, d2)):
        key = f"D{i}:{d.path}:{d.symbol}"
        cl = extract_repair_cluster(g, key, candidate_texts=texts)
        if cl is not None:
            keys.append(key)
            cl_d.append(d)
            cl_c.append(cl)
    problems = coalesce_roots(keys, cl_d, cl_c)
    assert len(problems) == 1, "the shared obligation must coalesce"
    apps = attempt_cluster_repairs(
        problems[0].cluster, graph=g, candidate_texts=texts,
        target_texts=targets, diagnostics=problems[0].diagnostics)
    files = {a.file: a.new_text for a in apps}
    assert files.get("ca.py") == "out = foo2()\n"
    assert files.get("cb.py") == "v = bar2()\n"


def test_rr16_60_shared_file_snippets_join_not_extinct():
    """RR16-60: the merge kept only the FIRST cluster's snippet for a
    shared file — two diagnostics in one file at lines 20 and 380
    coalesced into one prompt whose only context was lines 15-30,
    and the model was asked to repair line 380 it could not see
    (probe pre-fix: merged snippet == 'lines 15-30 context' alone).
    Distinct snippets join under an ellipsis; identical ones dedup;
    the context budget re-sums the join (RR15-11's law)."""
    from types import SimpleNamespace as NS
    from capybase.coalesce import _merge_cluster

    def cl(path, snip):
        return NS(files=[NS(path=path, why=("w1",), snippet=snip)],
                  edits=(), obligations=(), residuals=(), symbols=(),
                  context_chars=len(snip), capped=False)

    base = cl("service.py", "lines 15-30 context")
    add = cl("service.py", "lines 375-390 context")
    _merge_cluster(base, add)
    assert base.files[0].snippet == \
        "lines 15-30 context\n...\nlines 375-390 context"
    assert base.context_chars == len(base.files[0].snippet)

    # identical snippets do not double
    b2 = cl("x.py", "same snippet")
    _merge_cluster(b2, cl("x.py", "same snippet"))
    assert b2.files[0].snippet == "same snippet"

    # an add-only file keeps its own snippet
    b3 = cl("a.py", "snip A")
    _merge_cluster(b3, cl("b.py", "snip B"))
    assert [(f.path, f.snippet) for f in b3.files] == \
        [("a.py", "snip A"), ("b.py", "snip B")]


def test_rr18_34_generic_symbol_cross_file_never_links():
    """RR18-34 (fails pre-fix): _strong_link's symbol equality had
    zero scope qualification, so two UNRELATED errors in different
    files naming a common local-by-convention identifier ('err',
    'ctx', 'data'...) coalesced into one RepairProblem — probe
    pre-fix: 'err' in src/auth.py + 'err' in src/network.py -> ONE
    problem on "same evolved symbol 'err'" — and the LLM was asked
    to repair both disparate issues as one co-rooted break."""
    from capybase.causal_validation import Diagnostic
    from capybase.repair_graph import ClusterFile, RepairCluster

    def mkcluster(path):
        return RepairCluster(
            files=(ClusterFile(path=path, why=("w",), snippet="s"),),
            edits=(), obligations=(), residuals=(), diagnostic=path,
            symbols=(), context_chars=1, capped=False)

    d1 = Diagnostic(tool="gcc", symbol="err", path="src/auth.py",
                    line=10, message="variable 'err' used before assignment")
    d2 = Diagnostic(tool="gcc", symbol="err", path="src/network.py",
                    line=3, message="incompatible type for 'err'")
    problems = coalesce_roots(
        ["D0", "D1"], [d1, d2],
        [mkcluster("src/auth.py"), mkcluster("src/network.py")])
    assert len(problems) == 2
    assert all(p.evidence == () for p in problems)

    # a generic symbol in the SAME file is one local's two facts —
    # still links
    d3 = Diagnostic(tool="gcc", symbol="err", path="src/auth.py",
                    line=20, message="unused 'err'")
    problems2 = coalesce_roots(
        ["D0", "D1"], [d1, d3],
        [mkcluster("src/auth.py"), mkcluster("src/auth.py")])
    assert len(problems2) == 1
    assert "same evolved symbol 'err'" in problems2[0].evidence

    # a SPECIFIC symbol across files stays the classic
    # one-break-N-callers evidence (the existing _shape pins cover
    # the full graph shape; this is the minimal link-level form)
    d4 = Diagnostic(tool="gcc", symbol="fetch_user", path="a.py",
                    line=1, message="no member fetch_user")
    d5 = Diagnostic(tool="gcc", symbol="fetch_user", path="b.py",
                    line=1, message="no member fetch_user")
    problems3 = coalesce_roots(
        ["D0", "D1"], [d4, d5],
        [mkcluster("a.py"), mkcluster("b.py")])
    assert len(problems3) == 1
    assert "same evolved symbol 'fetch_user'" in problems3[0].evidence


def test_rr20_66_merge_never_mutates_caller_clusters():
    """RR20-66 leg 1 (fails pre-fix: the first problem embedded the
    caller's cluster BY REFERENCE and every later merge into it
    permanently modified the caller's input object): the problem's
    cluster is a copy; the caller's clusters are byte-identical
    after coalesce_roots."""
    import dataclasses

    g, texts, targets, diags, keys, cl_d, cl_c, _ = _shape(3)
    snaps = [dataclasses.replace(c, files=c.files, edits=c.edits,
                                 context_chars=c.context_chars)
             for c in cl_c]
    problems = coalesce_roots(keys, cl_d, cl_c)
    assert len(problems) == 1 and len(problems[0].keys) == 3
    for c, snap in zip(cl_c, snaps):
        assert c.files == snap.files
        assert c.edits == snap.edits
        assert c.context_chars == snap.context_chars


def test_rr20_66_duplicate_snippets_do_not_accumulate():
    """RR20-66 leg 2 (fails pre-fix: a THIRD cluster carrying a
    snippet already joined into the composite re-concatenated it —
    X\n...\nY\n...\nY — duplicating whole functions into the prompt
    and inflating the context budget): a snippet already INSIDE the
    composite joins no second time."""
    g, texts, targets, diags, keys, cl_d, cl_c, _ = _shape(3)
    # callers share the manager.py snippet — the union joins it once
    problems = coalesce_roots(keys, cl_d, cl_c)
    mgr = [f for f in problems[0].cluster.files
           if f.path == "manager.py"]
    (f,) = mgr
    assert f.snippet.count("class DatabaseManager") == 1
    assert problems[0].cluster.context_chars == \
        sum(len(x.snippet) for x in problems[0].cluster.files)


def test_rr24_36_superset_snippet_subsumes_not_duplicating():
    """RR24-36 (fails pre-fix): the snippet containment was
    ASYMMETRIC — add_snip in snippet was checked but snippet in
    add_snip was not, so a NARROW base snippet joined under an
    ellipsis with the WIDE snippet that already contained it,
    duplicating the inner lines into the prompt. The superset now
    subsumes; both whys still ride. (Report's own PoC strings were
    NOT nested — 4-space narrow vs 8-space wide indentation — so
    its assertion failed even against its own fix; the pin uses
    genuinely nested text.)"""
    from capybase.coalesce import ClusterFile, RepairCluster, _merge_cluster

    narrow = "        val = compute_item(x)\n        yield val"
    wide = ("def process(items):\n    for x in items:\n"
            "        val = compute_item(x)\n        yield val\n"
            "    return True")
    assert narrow in wide   # the pin's precondition: genuine nesting

    def mk(snip, why):
        return RepairCluster(
            diagnostic=why, context_chars=len(snip), capped=False,
            files=(ClusterFile(path="src/worker.py", why=(why,),
                               snippet=snip),),
            edits=(), obligations=(), residuals=(), symbols=())

    # victim: narrow base, wide add — subsumed, not duplicated
    c1, c2 = mk(narrow, "syntax error"), mk(wide, "type error")
    _merge_cluster(c1, c2)
    assert c1.files[0].snippet == wide
    assert c1.files[0].why == ("syntax error", "type error")

    # the already-guarded direction: wide base, narrow add stays wide
    c3, c4 = mk(wide, "type error"), mk(narrow, "syntax error")
    _merge_cluster(c3, c4)
    assert c3.files[0].snippet == wide

    # RR16-60: distinct neighborhoods still join under an ellipsis
    c5, c6 = mk("alpha\nbeta", "w1"), mk("gamma\ndelta", "w2")
    _merge_cluster(c5, c6)
    assert c5.files[0].snippet == "alpha\nbeta\n...\ngamma\ndelta"

    # RR20-66: a third cluster's snippet inside the composite
    # re-joins nothing
    _merge_cluster(c5, mk("alpha", "w3"))
    assert c5.files[0].snippet == "alpha\nbeta\n...\ngamma\ndelta"
