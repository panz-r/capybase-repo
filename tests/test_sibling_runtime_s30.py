"""S30-96: THE RUNTIME TRAJECTORY'S SIBLING MINING — the
families' real venue (S30-95's corpus-reach fact: the
conflict-file view found 1 family in 400 cases; the full venue is
the replayed series' OWN commit diffs). The repo-reading seat:
one commit's every changed path into the pure miners, the bytes
law (blob_bytes, surrogateescape at the difflib seam, -z paths),
the merge refusal (the lookahead law), the binary/oversized
guards (named, counted — never silent, never garbage into
difflib), and the census that counts every outcome."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.sibling_evidence import MAX_LINES
from capybase.sibling_runtime import (
    C_MERGE_SHAPED,
    C_MINED,
    P_BINARY,
    P_MINED,
    P_OVERSIZED,
    P_READ_FAILED,
    mine_commit,
    mine_series,
)


def _git(repo, *a, **kw):
    kw.setdefault("check", True)
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True, **kw)


def _commit(repo, files, msg):
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if content is None:
            target.unlink()
        elif isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", msg)
    return _git(repo, "rev-parse", "HEAD").stdout.strip()


def _repo(tmp_path):
    repo = Path(tempfile.mkdtemp(prefix="s30-96-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    return repo


# the venue shape: ONE commit's diff carries the family at TWO
# paths — a conflict-region view of either file alone sees each
# site once; the full-diff view is where they are SIBLINGS
F1_BEFORE = """\
def a():
    old_call(x)
    return 1

def b():
    old_call(y)
    return 2

def c():
    old_call(z)
    return 3
"""

F1_AFTER = F1_BEFORE.replace("old_call(", "new_call(")\
    .replace("new_call(x)", "new_call(x, cfg)")\
    .replace("new_call(y)", "new_call(y, cfg)")\
    .replace("new_call(z)", "new_call(z, cfg)")

F2_BEFORE = """\
def p():
    old_call(p1)
    return 1

def q():
    old_call(p2)
    return 2

def r():
    old_call(p3)
    return 3
"""

F2_AFTER = F2_BEFORE.replace("old_call(", "new_call(")\
    .replace("new_call(p1)", "new_call(p1, cfg)")\
    .replace("new_call(p2)", "new_call(p2, cfg)")\
    .replace("new_call(p3)", "new_call(p3, cfg)")


def test_the_family_is_mined_from_the_full_commit_diff(tmp_path):
    """THE VENUE FACT, LIVE: one commit's full diff carries the
    varying-argument family at BOTH paths — each path alone is a
    family (the corpus's conflict-file view can never see this);
    the census counts both."""
    repo = _repo(tmp_path)
    _commit(repo, {"f1.py": F1_BEFORE, "f2.py": F2_BEFORE,
                   "unrelated": "stay\n"}, "base")
    sha = _commit(repo, {"f1.py": F1_AFTER, "f2.py": F2_AFTER},
                  "the sweep")
    m = mine_commit(repo, sha)
    assert m.status == C_MINED
    fam_paths = {p.path: p.families for p in m.paths
                 if p.status == P_MINED}
    assert set(fam_paths) == {"f1.py", "f2.py"}
    for path, fams in fam_paths.items():
        assert len(fams) == 1, path
        f = fams[0]
        assert (f.callee_before, f.callee_after) == ("old_call",
                                                    "new_call")
        assert f.args_transform == "append:cfg"
        assert len(f.sites) == 3
        assert f.independent == 3
    census, mined = mine_series(repo, [sha])
    assert len(mined) == 1
    assert census.commits == 1
    assert census.mined_paths == 2
    assert census.paths_with_families == 2
    assert census.families == 2
    assert census.family_sites == 6
    assert census.family_independent == 6


def test_the_merge_commit_is_refused_and_counted(tmp_path):
    """THE LOOKAHEAD LAW at the mining seam: a merge's first-
    parent diff is the UPSTREAM side's edit — mining it would
    launder upstream edits as the topic's. Refused before ANY
    read, named merge_shaped, counted in the census."""
    repo = _repo(tmp_path)
    _commit(repo, {"f1.py": F1_BEFORE}, "base")
    _git(repo, "checkout", "-q", "-b", "topic")
    t = _commit(repo, {"f1.py": F1_AFTER}, "t1")
    _git(repo, "checkout", "-q", "main")
    _commit(repo, {"other.py": "up()\n"}, "u1")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "merge", "-q", "--no-ff", "-m", "m", "topic")
    merge = _git(repo, "rev-parse", "HEAD").stdout.strip()
    m = mine_commit(repo, merge)
    assert m.status == C_MERGE_SHAPED
    assert m.paths == []
    census, _ = mine_series(repo, [t, merge])
    assert census.commits == 2
    assert census.merge_shaped == 1
    assert census.mined_paths == 1   # only the topic commit


def test_binary_and_oversized_paths_are_named_and_counted(
        tmp_path):
    """A NUL-bearing blob is BINARY (never garbage lines into
    difflib); a >MAX_LINES path is OVERSIZED (the one bound,
    shared with the benchmark); both named, both counted — a
    silent exclusion would be a fake zero."""
    repo = _repo(tmp_path)
    _commit(repo, {"bin.dat": b"\x00\x01\x02",
                   "big.txt": "l\n" * 4}, "base")
    sha = _commit(repo, {"bin.dat": b"\x00\xff\xfe",
                         "big.txt": "l\n" * (MAX_LINES + 1),
                         "ok.py": F1_BEFORE}, "mixed")
    # ok.py added fresh: insert-only — sites possible, families
    # need replace pairs (none in an add) — still MINED honestly
    m = mine_commit(repo, sha)
    by = {p.path: p for p in m.paths}
    assert by["bin.dat"].status == P_BINARY
    assert by["big.txt"].status == P_OVERSIZED
    assert by["ok.py"].status == P_MINED
    census, _ = mine_series(repo, [sha])
    assert census.paths == 3
    assert census.binary_paths == 1
    assert census.oversized_paths == 1
    assert census.mined_paths == 1


def test_the_deleted_path_mines_with_the_empty_after_value(
        tmp_path):
    """The EMPTY STRING IS A VALUE: a deleted path's after-side
    is '' (blob_bytes' absent-path law) — the delete ops are
    honest mining input, never an error; the census carries the
    path as mined."""
    repo = _repo(tmp_path)
    _commit(repo, {"gone.py": F1_BEFORE}, "base")
    sha = _commit(repo, {"gone.py": None}, "delete it")
    m = mine_commit(repo, sha)
    assert m.status == C_MINED
    p = next(p for p in m.paths if p.path == "gone.py")
    assert p.status == P_MINED
    # the whole file is one delete-run per group: three distinct
    # removed-line groups... the file's def-blocks differ, so the
    # identical-pair grouping is honest whatever it finds — the
    # PIN is the no-crash + the counted path
    census, _ = mine_series(repo, [sha])
    assert census.paths == 1
    assert census.mined_paths == 1


def test_the_series_census_counts_sites_and_ladder_support(
        tmp_path):
    """The census's site/family columns over a two-commit series:
    the identical-pair sites (guard()-style, three repeats = one
    identity) AND the families, with family_sites and
    family_independent summed across commits."""
    repo = _repo(tmp_path)
    b1 = "def a():\n    g()\n    return 1\n\n" \
         "def b():\n    g()\n    return 2\n\n" \
         "def c():\n    g()\n    return 3\n"
    a1 = b1.replace("g()", "g(strict=True)")
    _commit(repo, {"s.py": b1, "f.py": F1_BEFORE}, "base")
    sha1 = _commit(repo, {"s.py": a1}, "the guard sweep")
    sha2 = _commit(repo, {"f.py": F1_AFTER}, "the call sweep")
    census, mined = mine_series(repo, [sha1, sha2])
    assert [m.status for m in mined] == [C_MINED, C_MINED]
    assert census.commits == 2
    assert census.paths == 2
    assert census.paths_with_sites == 1     # s.py's guard pair
    assert census.sites == 3                # repeats summed
    # THE DUPLICATION LAW AT THE CENSUS (S30-96b): the rows and
    # the IDENTITIES both carried — three mechanically-duplicated
    # guard() sites are ONE identity, the ladder's denominator
    assert census.site_identities == 1
    assert census.paths_with_families == 1  # f.py's family
    assert census.families == 1
    assert census.family_sites == 3
    assert census.family_independent == 3


def test_an_unreadable_side_is_never_an_empty_side(tmp_path):
    """THE S30-96b FIND, PINNED: a FAILED blob read is not an
    ABSENT path (blob_bytes collapses both to b'' — the failed
    after-side would mine as a fabricated whole-file DELETE, false
    evidence; probe-confirmed before the fix: status 'mined' on a
    commit whose after-blob was deleted). The TREE disambiguates
    (ls-tree names the entry without reading the blob):
    read_failed, named and counted — never mined."""
    repo = _repo(tmp_path)
    _commit(repo, {"m.py": F1_BEFORE}, "base")
    sha = _commit(repo, {"m.py": F1_AFTER}, "sweep")
    # remove the AFTER-side's loose object: the tree still names
    # the path, the blob is unreadable
    blob = _git(repo, "rev-parse", f"{sha}:m.py").stdout.strip()
    obj = repo / ".git" / "objects" / blob[:2] / blob[2:]
    assert obj.exists()
    obj.unlink()
    m = mine_commit(repo, sha)
    assert m.status == C_MINED
    p = next(p for p in m.paths if p.path == "m.py")
    assert p.status == P_READ_FAILED
    assert p.site_report is None       # never mined on a lie
    census, _ = mine_series(repo, [sha])
    assert census.paths == 1
    assert census.read_failed_paths == 1
    assert census.mined_paths == 0
    assert census.sites == 0
    # and the honest boundary: a path absent from the tree (the
    # deleted-path pin) still mines with the empty VALUE — the
    # distinction is failed-vs-absent, not empty-vs-nonempty
