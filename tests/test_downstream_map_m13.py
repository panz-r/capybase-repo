"""M13-3 (S30-54): THE DOWNSTREAM DEPENDENCY MAP — static, per
replay position, useful without lookahead. The registration's
example pinned verbatim: C1 introduces foo; C3 modifies (a body
edit — FILE granularity, propagated to the symbol's region); C6
CALLS foo (a pure call adds no symbols — the plan's texts are the
evidence, the mention kind). The trichotomy rides: a touch found
is SENSITIVE; absence is NO_KNOWN_DOWNSTREAM (never a safety
claim); an extraction gap anywhere is UNKNOWN (never silently
untouched). Deletions END obligations; renames MOVE them."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from capybase.series_plan import (
    NO_KNOWN_DOWNSTREAM,
    SENSITIVE,
    UNKNOWN,
    build_downstream_map,
    build_series_plan,
    file_region,
    symbol_region,
)


def _git(repo, *a, **kw):
    subprocess.run(["git", "-C", str(repo), *a], check=True,
                   capture_output=True, **kw)


def _repo(tmp, prefix):
    repo = Path(tempfile.mkdtemp(prefix=prefix, dir=str(tmp)))
    repo.mkdir(exist_ok=True)
    _git(repo, "init", "-q", "-b", "main")
    (repo / "seed.txt").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()

    def commit(msg, files):
        for name, text in files.items():
            p = repo / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)

    return repo, base, commit


def _series(tmp):
    """The registration's example, extended: C1 adds foo; C2
    unrelated; C3 modifies foo's body; C4 adds dead.py; C5 deletes
    it; C6 CALLS foo; C7 is a typechange (an extraction-UNKNOWN
    later commit)."""
    repo, base, commit = _repo(tmp, "m13-dsm-")
    commit("C1 add foo", {"a.py": "def foo():\n    return 1\n"})
    commit("C2 unrelated", {"b.txt": "hello\n"})
    commit("C3 modify foo body", {"a.py": "def foo():\n    return 2\n"})
    commit("C4 add dead", {"dead.py": "x = 1\n"})
    (repo / "dead.py").unlink()
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C5 delete dead")
    commit("C6 call foo", {
        "c.py": "from a import foo\n\n\ndef baz():\n"
                "    return foo() + 2\n"})
    # a typechange row (T) — an unsupported name-status shape, so
    # C7's extraction reads UNKNOWN
    (repo / "b.txt").unlink()
    os.symlink("hello", repo / "b.txt")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C7 typechange")
    plan = build_series_plan(repo, base, "HEAD")
    # RR20-20: a typechange now parses as a MODIFICATION (T handled);
    # the extraction-UNKNOWN state these pins exercise (the unknown-
    # propagation LAW) is manufactured directly on the facts.
    for c in plan.commits:
        if c.subject.endswith("typechange"):
            c.extraction = UNKNOWN
    return plan


def test_the_registered_example(tmp_path):
    """C1 introduces foo; C3 modifies; C6 calls -> foo is
    downstream-sensitive — the modify rides the FILE touch
    (propagated to the symbol's region), the call rides the MENTION
    (a pure call is invisible to symbol diffs)."""
    plan = _series(tmp_path)
    by_subject = {c.subject: c for c in plan.commits}
    m0 = build_downstream_map(plan, 0)      # after C1
    r = symbol_region("a.py", "foo")
    assert file_region("a.py") in m0.regions and r in m0.regions
    assert m0.sensitivity(r) == SENSITIVE
    by_kind = {}
    for t in m0.touches[r]:
        by_kind.setdefault(t.kind, []).append(t)
    # C3's body edit: the file touch, propagated to the symbol
    assert by_kind["file"][0].later_sha == by_subject[
        "C3 modify foo body"].sha
    # C6's call: the mention, naming the caller file
    mentions = by_kind["mention"]
    assert len(mentions) == 1
    assert mentions[0].later_sha == by_subject["C6 call foo"].sha
    assert mentions[0].evidence == "mention:foo in c.py"


def test_deletions_end_obligations(tmp_path):
    plan = _series(tmp_path)
    m3 = build_downstream_map(plan, 3)      # after C4 added dead.py
    assert file_region("dead.py") in m3.regions
    m4 = build_downstream_map(plan, 4)      # after C5 deleted it
    assert file_region("dead.py") not in m4.regions


def test_the_unknown_law(tmp_path):
    """An extraction-UNKNOWN later commit (C7's typechange) marks
    every UNTOUCHED obligation UNKNOWN — never silently untouched —
    while positive evidence on other regions still counts."""
    plan = _series(tmp_path)
    c7 = {c.subject: c for c in plan.commits}["C7 typechange"].sha
    m1 = build_downstream_map(plan, 1)      # after C2: b.txt held
    assert c7 in m1.unknown_later
    assert m1.sensitivity(file_region("b.txt")) == UNKNOWN
    assert m1.sensitivity(symbol_region("a.py", "foo")) == SENSITIVE


def test_the_rename_moves_obligations(tmp_path):
    repo, base, commit = _repo(tmp_path, "m13-ren-")
    commit("C1 add foo", {"a.py": "def foo():\n    return 1\n"})
    _git(repo, "mv", "a.py", "a2.py")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "C2 rename")
    commit("C3 edit after rename", {"a2.py": "def foo():\n    return 9\n"})
    plan = build_series_plan(repo, base, "HEAD")
    # before the rename: the rename itself touches the old regions
    m0 = build_downstream_map(plan, 0)
    assert m0.sensitivity(file_region("a.py")) == SENSITIVE
    r = symbol_region("a.py", "foo")
    assert m0.sensitivity(r) == SENSITIVE
    assert any(t.kind == "rename" for t in m0.touches[r])
    # after it: the obligations live under the NEW path
    m1 = build_downstream_map(plan, 1)
    assert file_region("a2.py") in m1.regions
    assert file_region("a.py") not in m1.regions
    assert symbol_region("a2.py", "foo") in m1.regions
    assert m1.sensitivity(symbol_region("a2.py", "foo")) == SENSITIVE


def test_no_known_downstream_never_claims_safety(tmp_path):
    """A clean series, no extraction gaps: an untouched obligation
    reads NO_KNOWN_DOWNSTREAM — absence of evidence, never a
    downstream-safety claim."""
    repo, base, commit = _repo(tmp_path, "m13-clean-")
    commit("C1 util", {"util.py": "def helper():\n    return 1\n"})
    commit("C2 other", {"other.py": "def bar():\n    return 2\n"})
    plan = build_series_plan(repo, base, "HEAD")
    m0 = build_downstream_map(plan, 0)
    assert m0.unknown_later == [] and m0.accumulation == "OK"
    assert m0.sensitivity(file_region("util.py")) == NO_KNOWN_DOWNSTREAM
    assert m0.sensitivity(
        symbol_region("util.py", "helper")) == NO_KNOWN_DOWNSTREAM


def test_the_import_is_stem_mention_evidence(tmp_path):
    """`import util` in a later file: the module-stem mention marks
    the FILE region (weak evidence — M13-4 weighs strength), and the
    called entity's own name marks its SYMBOL region."""
    repo, base, commit = _repo(tmp_path, "m13-imp-")
    commit("C1 util", {"util.py": "def helper():\n    return 1\n"})
    commit("C2 caller", {
        "caller.py": "import util\n\nprint(util.helper())\n"})
    plan = build_series_plan(repo, base, "HEAD")
    m0 = build_downstream_map(plan, 0)
    fr = file_region("util.py")
    sr = symbol_region("util.py", "helper")
    assert m0.sensitivity(fr) == SENSITIVE
    assert m0.sensitivity(sr) == SENSITIVE
    kinds = {(t.kind, t.evidence) for t in m0.touches[fr] + m0.touches[sr]}
    assert ("mention", "mention:util in caller.py") in kinds
    assert ("mention", "mention:helper in caller.py") in kinds


def test_the_symbols_kind_names_both_files(tmp_path):
    """A later commit ADDING or REMOVING an obligation's symbol NAME
    is the `symbols` kind — and the label names BOTH files (the
    S30-52b law: a cross-file hit misattributed to one file is a
    false dependency story). Removal also ends the symbol's own
    obligation at the later position."""
    repo, base, commit = _repo(tmp_path, "m13-sym-")
    commit("C1 add foo", {"a.py": "def foo():\n    return 1\n"})
    commit("C2 remove foo", {"a.py": "def qux():\n    return 1\n"})
    commit("C3 foo elsewhere", {"b.py": "def foo():\n    return 5\n"})
    plan = build_series_plan(repo, base, "HEAD")
    m0 = build_downstream_map(plan, 0)
    r = symbol_region("a.py", "foo")
    kinds = {(t.kind, t.evidence) for t in m0.touches[r]}
    assert ("symbols", "symbols:a.py->a.py:foo") in kinds  # removed
    assert ("symbols", "symbols:a.py->b.py:foo") in kinds  # cross-file
    assert ("file", "file:a.py") in kinds                  # propagated
    # after C2 the removal has LANDED: foo is no longer an
    # obligation of a.py (qux is); C3's foo belongs to b.py alone
    m1 = build_downstream_map(plan, 1)
    assert r not in m1.regions
    assert symbol_region("a.py", "qux") in m1.regions


def test_the_unknown_accumulation_law(tmp_path):
    """An extraction-UNKNOWN commit at or before the position makes
    the obligation set a LOWER BOUND (its rows may be partial): even
    with NOTHING later (unknown_later empty), untouched regions read
    UNKNOWN — NO_KNOWN_DOWNSTREAM is unsound past an unknown
    accumulation."""
    plan = _series(tmp_path)
    m6 = build_downstream_map(plan, 6)     # the typechange commit
    assert m6.unknown_later == []          # nothing later at all
    assert m6.accumulation == UNKNOWN
    assert m6.sensitivity(file_region("a.py")) == UNKNOWN


def test_the_position_outside_the_series_is_refused(tmp_path):
    plan = _series(tmp_path)
    for bad in (-1, len(plan.commits)):
        try:
            build_downstream_map(plan, bad)
        except ValueError:
            continue
        raise AssertionError(f"position {bad} accepted")


def test_rr18_53_operator_symbols_mention_downstream(tmp_path):
    """RR18-53 (fails pre-fix): the mention regex used \\b on both
    ends — a punctuation-TERMINATED symbol (C++ free-function
    operator overloads: operator*, operator[], operator== — real
    shapes the structural adapter enumerates) followed by '(' or
    ';' in actual code never matched: probe pre-fix end-to-end,
    C1 added 'operator*' to linalg.h (verified in added_symbols),
    C2's main.cpp called m.operator*(m), and the map reported
    NO_KNOWN_DOWNSTREAM with ZERO touches — a later commit's live
    dependency invisible, the planner free to reorder/squash the
    operator's introducing commit."""
    repo, base, commit = _repo(tmp_path, "rr18-53-")
    commit("C1 add operator*", {
        "linalg.h": ("#pragma once\n"
                     "struct Matrix { int d[4]; };\n"
                     "Matrix operator*(const Matrix& a, "
                     "const Matrix& b);\n")})
    commit("C2 use operator*", {
        "main.cpp": ('#include "linalg.h"\n'
                     "Matrix exp(Matrix& m) { "
                     "return m.operator*(m); }\n")})
    plan = build_series_plan(repo, base, "HEAD")
    assert "operator*" in plan.commits[0].added_symbols["linalg.h"]
    m0 = build_downstream_map(plan, 0)
    r = symbol_region("linalg.h", "operator*")
    assert m0.sensitivity(r) == SENSITIVE
    mentions = [t for t in m0.touches[r] if t.kind == "mention"]
    assert mentions and mentions[0].evidence == \
        "mention:operator* in main.cpp"


def test_rr24_47_post_rename_edits_touch_the_canonical_region():
    """RR24-47 (fails pre-fix): the downstream walk intersected a
    STATIC files_obl — a rename at C_j moved the obligation file but
    the set still held the dead name, so C_{j+1}'s edits of the new
    path read as NO_KNOWN_DOWNSTREAM (unsafe reorderings under the
    false belief nothing later touches the file). Aliases track the
    CURRENT path; regions stay keyed by the canonical name the
    sensitivity queries ask by."""
    from capybase.series_plan import (
        build_downstream_map, SeriesPlan, CommitFacts)

    c0 = CommitFacts(sha="c0", files=["old.py"],
                     added_symbols={"old.py": ["foo"]})
    c1 = CommitFacts(sha="c1", files=["new.py"],
                     renames={"old.py": "new.py"})
    c2 = CommitFacts(sha="c2", files=["new.py"],
                     added_symbols={"new.py": ["bar"]})
    dm = build_downstream_map(
        SeriesPlan(commits=[c0, c1, c2], dependencies={}), 0)
    assert [t.later_sha for t in dm.touches["file:old.py"]] == \
        ["c1", "c2"]
    # the file's symbol region rides the post-rename edit too
    assert [t.later_sha for t in dm.touches["sym:old.py::foo"]] == \
        ["c1", "c2"]

    # CHAINED renames keep tracking the same obligation
    d1 = CommitFacts(sha="c1", files=["mid.py"],
                     renames={"old.py": "mid.py"})
    d2 = CommitFacts(sha="c2", files=["final.py"],
                     renames={"mid.py": "final.py"})
    d3 = CommitFacts(sha="c3", files=["final.py"])
    dm2 = build_downstream_map(
        SeriesPlan(commits=[c0, d1, d2, d3], dependencies={}), 0)
    assert [t.later_sha for t in dm2.touches["file:old.py"]] == \
        ["c1", "c2", "c3"]

    # no-rename control: today's behavior unchanged
    a0 = CommitFacts(sha="a0", files=["x.py"],
                     added_symbols={"x.py": ["s"]})
    a1 = CommitFacts(sha="a1", files=["x.py"])
    dm3 = build_downstream_map(
        SeriesPlan(commits=[a0, a1], dependencies={}), 0)
    assert [t.later_sha for t in dm3.touches["file:x.py"]] == ["a1"]


def test_rr25_31_generator_lookahead_and_region_dedupe():
    """RR25-31 (the report's law: two passes over a GENERATOR
    lookahead exhausted it at clean_shas, conflict_shas read
    EMPTY, and a conflicting toucher fell through to the weak
    survival fallback — classified preserved (rung +1) where the
    module's law says 'a conflict always outranks both' (rung
    -1)); an empty '' sha in either set matched any '' toucher;
    and duplicate dmap.regions entries double-counted the rung.
    The lookahead materializes ONCE, '' shas and '' touchers
    match nothing, and regions dedupe."""
    from types import SimpleNamespace

    from capybase.continuity import (
        CONFLICT, ContinuityAssessment, downstream_continuity)
    from capybase.lookahead import CLEAN

    def _ev(commit, cls):
        return SimpleNamespace(commit=commit, classification=cls)

    def _touch(sha):
        return SimpleNamespace(later_sha=sha)

    dmap = SimpleNamespace(
        regions=["r1", "r1"],           # duplicate entry
        sensitivity=lambda r: "SENSITIVE",
        touches={"r1": [_touch("cafe")],
                 # an empty-sha toucher matches nothing
                 })

    # the GENERATOR: the conflict must outrank the survival flag
    gen = (e for e in [_ev("cafe", CONFLICT)])
    a = downstream_continuity(
        dmap, lookahead=gen, survived={"r1": True})
    assert a.broken == ["r1"]           # once, not twice
    assert a.preserved == []
    assert a.rung_value() == -1

    # the clean path: toucher proven clean
    gen2 = (e for e in [_ev("cafe", CLEAN)])
    a2 = downstream_continuity(dmap, lookahead=gen2)
    assert a2.preserved == ["r1"]
    assert a2.rung_value() == 1

    # '' shas never match: an unattributed conflict/clean evidence
    # and an empty-sha toucher read unknown
    dmap2 = SimpleNamespace(
        regions=["r2"],
        sensitivity=lambda r: "SENSITIVE",
        touches={"r2": [_touch(""), _touch("dead")]})
    a3 = downstream_continuity(
        dmap2,
        lookahead=[_ev("", CONFLICT), _ev("", CLEAN)])
    assert a3.unknown == ["r2"]
    # undecidable is None, never a number (the honest gap)
    assert a3.rung_value() is None
