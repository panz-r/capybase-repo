"""M13-1 (S30-52): THE SERIES PLAN — the immutable half of the
stack-aware replay foundation, pinned on the synthetic five-commit
stack of the registration: the dependency trichotomy (positive
evidence only — shared files, shared symbols, rename links;
NO_KNOWN_DEPENDENCY never claims independence; UNKNOWN for
undecidable extractions), the fixed replay order, the renames
recorded, and the projection's freshness contract."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.series_plan import (
    DEPENDENT,
    NO_KNOWN_DEPENDENCY,
    UNKNOWN,
    build_series_plan,
)


def _git(repo, *a, **kw):
    subprocess.run(["git", "-C", str(repo), *a], check=True,
                   capture_output=True, **kw)


def _git_text(repo, *a):
    """As ``_git``, returning the run so that a read (rev-parse, diff)
    can be inspected."""
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _stack(tmp):
    """The synthetic five-commit stack: C1 adds foo; C2 adds bar
    calling foo (symbol-dependent); C3 touches an unrelated file;
    C4 renames foo->foo2; C5 calls foo2 (rename-dependent)."""
    repo = Path(tempfile.mkdtemp(prefix="m13-stack-", dir=str(tmp)))
    repo.mkdir(exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "seed.txt").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()

    def _commit(msg, files):
        for name, text in files.items():
            p = repo / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)

    _commit("C1 add foo", {"a.py": "def foo():\n    return 1\n"})
    _commit("C2 bar calls foo", {
        "a.py": "def foo():\n    return 1\n\n\ndef bar():\n"
                "    return foo() + 1\n"})
    _commit("C3 unrelated", {"b.txt": "hello\n"})
    _git(repo, "mv", "a.py", "a2.py")
    _commit("C4 rename a.py -> a2.py", {})
    _commit("C5 call foo via new module", {
        "c.py": "from a2 import foo\n\n\ndef baz():\n"
                "    return foo() + 2\n"})
    return repo, base


def test_the_five_commit_dependency_graph(tmp_path):
    repo, base = _stack(tmp_path)
    plan = build_series_plan(repo, base, "HEAD")
    assert plan.replay_order_status == "OK"
    assert len(plan.commits) == 5
    by_subject = {c.subject: c for c in plan.commits}
    shas = {s: c.sha for s, c in by_subject.items()}

    def dep(later, earlier):
        return plan.dependency(shas[later], shas[earlier])

    # C2 depends on C1 (the shared file AND the shared symbol)
    d21 = dep("C2 bar calls foo", "C1 add foo")
    assert d21.kind == DEPENDENT
    assert any(e.startswith("file:") for e in d21.evidence)
    # C3: no positive evidence against C1/C2 — NO_KNOWN (never
    # independence)
    for earlier in ("C1 add foo", "C2 bar calls foo"):
        d = dep("C3 unrelated", earlier)
        assert d.kind == NO_KNOWN_DEPENDENCY, (earlier, d)
        assert d.evidence == []
    # C5 depends on C4 (the rename link: the new module name)
    d54 = dep("C5 call foo via new module", "C4 rename a.py -> a2.py")
    assert d54.kind == DEPENDENT
    # the rename recorded on C4
    c4 = by_subject["C4 rename a.py -> a2.py"]
    assert c4.renames.get("a.py") == "a2.py"
    # C5 vs C1: NO_KNOWN (the file was renamed away before C5)
    d51 = dep("C5 call foo via new module", "C1 add foo")
    assert d51.kind == NO_KNOWN_DEPENDENCY


def test_the_unknown_shapes_never_flatten(tmp_path):
    repo, base = _stack(tmp_path)
    # an unsupported range -> the ORDER itself is UNKNOWN, not a
    # flattened guess
    plan = build_series_plan(repo, "no-such-base", "HEAD")
    assert plan.replay_order_status == UNKNOWN
    assert plan.commits == []


def _rename_stack(tmp):
    """A rename-bearing stack: C1 adds a.py (foo+bar); C2 PURE-renames
    a.py -> a2.py (content untouched); C3 adds b.py (bee); C4 renames
    b.py -> b2.py WHILE adding `extra` (the rename+edit shape)."""
    repo = Path(tempfile.mkdtemp(prefix="m13-ren36-", dir=str(tmp)))
    repo.mkdir(exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "seed.txt").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()

    def _commit(msg, files):
        for name, text in files.items():
            p = repo / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)

    _commit("C1 add foo+bar", {
        "a.py": "def foo():\n    return 1\n\n\ndef bar():\n"
                "    return 2\n"})
    _git(repo, "mv", "a.py", "a2.py")
    _commit("C2 pure rename", {})
    _commit("C3 add b.py", {
        "b.py": "def bee():\n    return 3\n\n\ndef boo():\n"
                "    return 4\n\n\ndef baa():\n    return 5\n"})
    _git(repo, "mv", "b.py", "b2.py")
    (repo / "b2.py").write_text(
        "def bee():\n    return 3\n\n\ndef boo():\n    return 4\n\n\n"
        "def baa():\n    return 5\n\n\ndef extra():\n    return 6\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C4 rename b.py -> b2.py + add extra")
    return repo, base


def test_the_renames_parent_query_uses_the_old_path(tmp_path):
    """RR-F-36: a rename's symbol diff must query the parent at the
    PRE-RENAME path. The new path never existed in {sha}^ — the failed
    show fell back to empty and _symbol_diff("", new) marked EVERY
    symbol in the renamed file as added (phantom DEPENDENT edges;
    downstream symbol obligations for functions the commit never
    touched)."""
    from capybase.series_plan import (
        build_downstream_map, file_region, symbol_region)

    repo, base = _rename_stack(tmp_path)
    plan = build_series_plan(repo, base, "HEAD")
    by_subject = {c.subject: c for c in plan.commits}
    shas = {s: c.sha for s, c in by_subject.items()}

    # 1. a PURE rename is symbol-neutral: nothing added, nothing
    #    removed (pre-fix: added_symbols[a2.py] == [bar, foo])
    c2 = by_subject["C2 pure rename"]
    assert c2.renames.get("a.py") == "a2.py"
    assert "a2.py" not in c2.added_symbols
    assert "a2.py" not in c2.removed_symbols
    # ...and it mints NO PHANTOM-SYMBOL dependency on the commit that
    # added those symbols (pre-fix: DEPENDENT via "symbols:"). RR20-19
    # EVOLVED: the rename DOES carry a direct rename-pre link (the
    # rename needs the file C1 created — a true structural coupling),
    # so the edge is DEPENDENT, but never via symbol evidence.
    d = plan.dependency(shas["C2 pure rename"], shas["C1 add foo+bar"])
    assert not any(e.startswith("symbols:") for e in d.evidence), \
        d.evidence
    assert any(e == "rename-pre:a.py->a2.py" for e in d.evidence), \
        d.evidence

    # 2. a rename WITH an edit diffs the parent's true content: only
    #    the genuinely-added symbol appears (pre-fix: every symbol)
    c4 = by_subject["C4 rename b.py -> b2.py + add extra"]
    assert c4.added_symbols.get("b2.py") == ["extra"]
    assert "b2.py" not in c4.removed_symbols  # bee carried, not removed

    # 3. the spurious-SENSITIVE shape: a window whose FIRST commit is
    #    the pure rename (the range starts at C1's sha, so the rename
    #    leads the plan) — the file obligation is real, but NO symbol
    #    obligations may sprout for pre-existing functions
    #    (pre-fix: symbol_region("a2.py", "foo") seeded -> SENSITIVE)
    plan2 = build_series_plan(repo, shas["C1 add foo+bar"], "HEAD")
    m0 = build_downstream_map(plan2, 0)
    assert file_region("a2.py") in m0.regions
    assert symbol_region("a2.py", "foo") not in m0.regions
    assert symbol_region("a2.py", "bar") not in m0.regions

    # 4. no-regression: with the add BEFORE the rename in-window, the
    #    rename-move still carries the obligations to the new path
    m1 = build_downstream_map(plan, 1)
    assert symbol_region("a2.py", "foo") in m1.regions
    assert symbol_region("a2.py", "bar") in m1.regions


def test_rr14_06_language_detection_uses_the_shared_map():
    """RR14-06 (fails pre-fix): _detect_language hardcoded a
    python/rust/c-family extension map — go/ts/js/java files returned
    '' and _symbol_diff aborted, leaving the series facts with empty
    symbols_added/removed for exactly those languages. The ONE source
    of truth is conflict_extractor.detect_language (backed by
    EXTENSION_TO_LANGUAGE), which also strips ':line:col' tails."""
    from capybase.series_plan import _detect_language
    assert _detect_language("a/b.go") == "go"
    assert _detect_language("x.ts") == "typescript"
    assert _detect_language("y.tsx") == "typescript"
    assert _detect_language("z.js") == "javascript"
    assert _detect_language("W.java") == "java"
    # controls: the previously-covered languages are unchanged
    assert _detect_language("k.py") == "python"
    assert _detect_language("m.rs") == "rust"
    assert _detect_language("n.cpp") == "cpp"
    assert _detect_language("q.hpp") == "cpp"
    # unknown stays falsy; conflict-path tails are tolerated
    assert not _detect_language("noext")
    assert _detect_language("src/f.rs:1:0") == "rust"


def test_rr15_24_orphan_root_commits_extract(tmp_path):
    """RR15-24 (fails pre-fix): build_series_plan unconditionally
    diffed sha^ — an orphan branch's ROOT commit (no parent) exited
    128 and degraded the commit AND every dependency edge touching it
    to UNKNOWN (probe pre-fix on a real orphan branch: extraction
    UNKNOWN, files []). Roots diff against git's canonical empty
    tree; the parent-blob read returns empty (a root's parent is
    nothing, so every symbol reads as ADDED)."""
    import subprocess
    from capybase.series_plan import build_series_plan
    repo = tmp_path / "r"
    repo.mkdir()

    def g(*a):
        subprocess.run(["git", *a], cwd=repo, check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    (repo / "m.py").write_text("x = 1\n")
    g("add", "-A")
    g("-c", "user.email=a@b", "-c", "user.name=a",
      "commit", "-qm", "main root")
    g("checkout", "--orphan", "topic")
    (repo / "t.py").write_text("def t():\n    return 1\n")
    g("add", "-A")
    g("-c", "user.email=a@b", "-c", "user.name=a",
      "commit", "-qm", "orphan root")
    (repo / "t.py").write_text("def t():\n    return 2\n")
    g("add", "-A")
    g("-c", "user.email=a@b", "-c", "user.name=a",
      "commit", "-qm", "orphan second")
    plan = build_series_plan(str(repo), "main", "topic")
    assert len(plan.commits) == 2
    root_cf = plan.commits[0]
    from capybase.series_plan import UNKNOWN
    assert root_cf.extraction is not UNKNOWN  # RR43-41: the defused duplicate dropped
    assert root_cf.files == ["m.py", "t.py"]
    assert plan.commits[1].extraction is not UNKNOWN


def test_rr17_19_generic_stems_mint_no_downstream_mentions(tmp_path):
    """RR17-19 (RR16-36's law at the downstream-mention site): the
    mention scan searched every downstream file for the obligation
    module's BARE stem — 'types'/'log'/'error' appear in nearly
    every file's comments and annotations, and each match minted a
    'mention' edge (probe shape: an obligation on types.py plus a
    downstream commit whose unrelated file merely SAYS 'types' in a
    comment). Generic stems are gated by the module's reserved set;
    a DISTINCTIVE stem still mints its mention edge."""
    from capybase.series_plan import (
        build_downstream_map, build_series_plan, file_region)

    repo = Path(tempfile.mkdtemp(prefix="m13-rr19-", dir=str(tmp_path)))
    repo.mkdir(exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "seed.txt").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()

    def _commit(msg, files):
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)

    _commit("C1 add types+gateway", {
        "types.py": "KIND = 1\n",
        "gateway.py": "PORT = 2\n"})
    # C2: an unrelated file whose COMMENT says 'types' — not an
    # import of the obligation's module
    _commit("C2 unrelated comment", {
        "unrelated.py": "# check the types carefully\n"
                        "def go():\n    return 0\n"})

    plan = build_series_plan(repo, base, "HEAD")
    m0 = build_downstream_map(plan, 0)
    types_region = file_region("types.py")
    mentions = sorted(
        t for r, touches in m0.touches.items()
        if r == types_region
        for t in touches if t.kind == "mention")
    assert mentions == []            # pre-fix: mention:types minted

    # the DISTINCTIVE control: gateway's stem in a real downstream
    # file still mints its (weak) mention edge
    _commit("C3 says gateway", {
        "caller.py": "# wired through the gateway\ndef call():\n"
                     "    return 1\n"})
    plan3 = build_series_plan(repo, base, "HEAD")   # include C3
    m3 = build_downstream_map(plan3, 0)
    gw_mentions = sorted(
        t for r, touches in m3.touches.items()
        if r == file_region("gateway.py")
        for t in touches if t.kind == "mention")
    assert gw_mentions, "the distinctive-stem mention edge died"

    # the REFINEMENT's leg (M13-4's own designed case, caught by the
    # full gate on test_the_import_is_stem_mention_evidence): a
    # RESERVED stem in a real IMPORT line is evidence by construction
    # — the blanket silence of the first cut of this fix broke it
    _commit("C4 imports types", {
        "importer.py": "import types\n\n\ndef use():\n"
                       "    return types\n"})
    plan4 = build_series_plan(repo, base, "HEAD")   # include C4
    m4 = build_downstream_map(plan4, 0)
    imp_mentions = sorted(
        t for r, touches in m4.touches.items()
        if r == types_region
        for t in touches if t.kind == "mention")
    assert imp_mentions, \
        "a genuine import of a reserved-stem module must mint"


def test_rr20_19_edit_then_rename_is_a_dependency(tmp_path):
    """RR20-19 (fails pre-fix: NO_KNOWN_DEPENDENCY): C1 modifies
    a.py; C2 renames a.py -> moved/a.py. The dependency walk checked
    only EARLIER renames — the later commit's rename of a path the
    earlier commit touched shared no file (new name != old name) and
    produced no evidence, so the edit that motivated the rename read
    as reorderable-independent."""
    import shutil
    from pathlib import Path
    import tempfile
    from capybase.series_plan import build_series_plan

    repo = Path(tempfile.mkdtemp(prefix="rr20-19-", dir=str(tmp_path)))
    try:
        _git_text(repo, "init", "-q", "-b", "main")
        _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "seed", "--allow-empty")
        base = _git_text(repo, "rev-parse", "HEAD").stdout.strip()
        (repo / "a.py").write_text("def foo():\n    return 1\n")
        _git_text(repo, "add", "-A")
        _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C1 edit a.py")
        c1 = _git_text(repo, "rev-parse", "HEAD").stdout.strip()
        (repo / "moved").mkdir()
        _git_text(repo, "mv", "a.py", "moved/a.py")
        _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C2 rename")
        c2 = _git_text(repo, "rev-parse", "HEAD").stdout.strip()
        plan = build_series_plan(repo, base, "HEAD")
        edge = plan.dependencies[(c2, c1)]
        # the honest assertion: evidence names the rename link
        assert "rename-pre:a.py->moved/a.py" in edge.evidence
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def test_rr20_20_typechange_is_a_modification_not_unknown(tmp_path):
    """RR20-20 (fails pre-fix: the commit's extraction degrades to
    UNKNOWN and every edge touching it becomes kind=UNKNOWN): a
    symlink -> regular file flip emits status T; it IS a content
    modification of the path."""
    import os
    import shutil
    from pathlib import Path
    import tempfile
    from capybase.series_plan import build_series_plan

    repo = Path(tempfile.mkdtemp(prefix="rr20-20-", dir=str(tmp_path)))
    try:
        _git_text(repo, "init", "-q", "-b", "main")
        _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "seed", "--allow-empty")
        base = _git_text(repo, "rev-parse", "HEAD").stdout.strip()
        (repo / "target.txt").write_text("body\n")
        os.symlink("target.txt", repo / "a.py")
        _git_text(repo, "add", "-A")
        _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C1 symlink")
        c1 = _git_text(repo, "rev-parse", "HEAD").stdout.strip()
        os.remove(repo / "a.py")          # unlink the SYMLINK
        (repo / "a.py").write_text("def foo():\n    return 2\n")
        _git_text(repo, "add", "-A")
        _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", "C2 flip type")
        c2 = _git_text(repo, "rev-parse", "HEAD").stdout.strip()
        # confirm the fixture actually produced a T row
        ns = _git_text(repo, "diff", "--name-status", "-M", f"{c1}", c2)
        assert ns.stdout.startswith("T\t") or "\nT\t" in ns.stdout
        plan = build_series_plan(repo, base, "HEAD")
        edge = plan.dependencies[(c2, c1)]
        # pre-fix: kind == UNKNOWN for the degraded extraction
        assert "file:a.py" in getattr(edge, "evidence", ())
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def test_a_reserved_stem_an_import_names_is_a_dependency(tmp_path):
    """The dependency walk silenced a reserved stem outright, while the
    downstream map — the same law, one file down — lets it match on
    import lines, because an import of a generic name IS a module
    reference. A module renamed to util.py and imported by the next
    commit read NO_KNOWN_DEPENDENCY, and origin selection could skip an
    origin the map's own evidence supports."""
    repo = Path(tempfile.mkdtemp(prefix="reserved-stem-", dir=str(tmp_path)))
    _git_text(repo, "init", "-q", "-b", "main")
    _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
              "commit", "-qm", "seed", "--allow-empty")
    base = _git_text(repo, "rev-parse", "HEAD").stdout.strip()

    def _sha():
        return _git_text(repo, "rev-parse", "HEAD").stdout.strip()

    (repo / "helpers_old.py").write_text("def thing():\n    return 1\n")
    _git_text(repo, "add", "-A")
    _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
              "commit", "-qm", "C1 add the helper")
    _git_text(repo, "mv", "helpers_old.py", "util.py")
    _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
              "commit", "-qm", "C2 rename to util")
    c2 = _sha()
    (repo / "caller.py").write_text(
        "from util import thing\n\n\ndef run():\n    return thing()\n")
    _git_text(repo, "add", "-A")
    _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
              "commit", "-qm", "C3 import util")
    c3 = _sha()
    (repo / "notes.txt").write_text("the util folder holds shared helpers\n")
    _git_text(repo, "add", "-A")
    _git_text(repo, "-c", "user.email=t@t", "-c", "user.name=t",
              "commit", "-qm", "C4 prose")
    c4 = _sha()

    plan = build_series_plan(repo, base, "HEAD")
    edge = plan.dependencies[(c3, c2)]
    assert edge.kind == DEPENDENT, edge.evidence
    assert any(e.startswith("rename-mention:helpers_old.py->util.py")
               for e in edge.evidence), edge.evidence
    # the reserved stem in prose alone is still no mention
    prose = plan.dependencies[(c4, c2)]
    assert prose.kind == NO_KNOWN_DEPENDENCY, prose.evidence
