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


def test_rr19_42_root_commit_is_named_and_skipped(tmp_path):
    """RR19-42 (fails pre-fix at both the storm and the fabrication): a
    root commit has no parent — diff-tree --root listed the WHOLE tree
    and every path's before-side spawned TWO doomed subprocesses against
    the invalid 'sha^' (2N for N paths), then mined each file as a
    fabricated add-from-empty. The root commit is now named and skipped
    with ONE probe — the merge refusal's boundary sibling (an import is
    not an edit) — and the census carries its own counter (folded like
    merge_shaped, never into errors). Controls: a normal commit still
    mines, a merge commit still refuses."""
    import subprocess
    from pathlib import Path as P
    from capybase.sibling_runtime import mine_commit, _fold
    from capybase.sibling_runtime import SeriesCensus
    repo = tmp_path / "r"
    repo.mkdir()
    def _git(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True)
    _git("init", "-q", "-b", "main")
    (repo / "a.py").write_text("def f():\n    x = 1\n    x = 2\n")
    (repo / "b.py").write_text("def g():\n    y = 1\n    y = 2\n")
    _git("add", ".")
    _git("commit", "-qm", "the root import")
    root = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    m = mine_commit(repo, root)
    assert m.status == "root_commit", m.status
    assert m.paths == [], m.paths  # nothing fabricated
    census = SeriesCensus()
    _fold(census, m)
    assert census.root_commits == 1
    assert census.errors == 0 and census.mined_paths == 0
    # control: a normal commit still mines its changed paths
    (repo / "c.py").write_text("def h():\n    z = 1\n    z = 2\n")
    _git("add", ".")
    _git("commit", "-qm", "add one file")
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    m2 = mine_commit(repo, head)
    assert m2.status == "mined" and len(m2.paths) == 1, (m2.status, m2.paths)


def test_rr22_21_gitlink_and_tree_entries_are_not_read_failures(tmp_path):
    """RR22-21 (fails pre-fix): _in_tree counted ANY tree entry, so a
    submodule gitlink — whose git show read FAILS on this git
    ('fatal: bad object', rc 128, live-probed; the report's
    'commit <hash>' bytes never happen here) — was reported
    read_failed, polluting the census with a phantom I/O failure on
    every submodule bump. Only BLOB modes (100644/100755/120000)
    count now; a gitlink reads as the honest empty VALUE, same as an
    absent path."""
    import subprocess
    repo = tmp_path / "r"
    sub = tmp_path / "sub"
    sub.mkdir()
    _git(sub, "init", "-q", "-b", "main")
    (sub / "a.txt").write_text("hi\n")
    _git(sub, "add", ".")
    _git(sub, "commit", "-q", "-m", "sub")
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "base")
    # register the gitlink without the submodule machinery: point a
    # tree entry at the sub repo's HEAD
    sub_sha = _git(sub, "rev-parse", "HEAD").stdout.strip()
    _git(repo, "update-index", "--add", "--cacheinfo", "160000",
         sub_sha, "vendor/sub")
    _git(repo, "commit", "-q", "-m", "add gitlink")
    # the gitlink read fails (bad object), the tree LISTS it — the
    # disambiguator must not call that a read failure
    from capybase.sibling_runtime import _in_tree, _read_side
    assert _in_tree(repo, "HEAD", "vendor/sub") is False
    assert _read_side(repo, "HEAD", "vendor/sub") == ("mined", "")
    # blob entries of every mode still count (controls)
    assert _in_tree(repo, "HEAD", "f.txt") is True
    assert _read_side(repo, "HEAD", "f.txt") == ("mined", "x\n")
    # a genuinely absent path stays absent (control)
    assert _in_tree(repo, "HEAD", "gone.txt") is False


def test_rr25_22_exact_sep_multiline_families_and_bound(tmp_path):
    """RR25-22 (probe verbatim: an 8-char '========' RST-style
    underline inside OURS matched startswith('=======') — the
    state flipped to theirs early and the side read
    ['    return 1\\n', '=======\\n', 'def theirs():\\n',
    '    return 2\\n'] — ours code AND the raw separator as
    theirs, misclassifying applied sites as conflict_local).
    The separator is EXACTLY seven '=' (git never labels it),
    a malformed hunk (end/start with no separator) unsticks the
    walk, mine_commit rides the MULTI-LINE call families (S30-96:
    137 multi-line vs THREE single-line call replacements in real
    sweeps), and TRAJECTORY_MINING_MAX is enforced in mine_series
    itself with the truncation counted."""
    import subprocess

    from capybase.sibling_runtime import (
        TRAJECTORY_MINING_MAX, mine_commit, mine_series,
        theirs_sides)

    d = tmp_path / "conf"
    d.mkdir()
    (d / "conf.py").write_text(
        "<<<<<<< HEAD\n"
        "def ours():\n"
        "========\n"          # 8 '=' — an RST underline, not a sep
        "    return 1\n"
        "=======\n"           # the real separator (7 '=')
        "def theirs():\n"
        "    return 2\n"
        ">>>>>>> topic\n")
    assert theirs_sides(d, "conf.py") == [
        ["def theirs():\n", "    return 2\n"]]
    # malformed hunk (end with no separator) unsticks the walk;
    # the FOLLOWING good hunk still parses
    (d / "conf.py").write_text(
        "<<<<<<< HEAD\n"
        "orphan\n"
        ">>>>>>> topic\n"
        "<<<<<<< HEAD\n"
        "x\n"
        "=======\n"
        "y\n"
        ">>>>>>> topic\n")
    assert theirs_sides(d, "conf.py") == [["y\n"]]

    # a multi-line call family mines through mine_commit
    repo = tmp_path / "repo"
    repo.mkdir()

    def g(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-qm", "empty", "--allow-empty")
    before = "".join(
        f"fn work{i}() {{\n    old_call({i});\n}}\n"
        for i in range(3))
    (repo / "lib.rs").write_text(before)
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-qm", "base")
    after = "".join(
        f"fn work{i}() {{\n    new_call({i});\n}}\n"
        for i in range(3))
    (repo / "lib.rs").write_text(after)
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-qm", "sweep")
    sha = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True).stdout.strip()
    m = mine_commit(repo, sha)
    assert any(p.families for p in m.paths), \
        [(p.status, len(p.families or [])) for p in m.paths]

    # the bound: 40 shas -> the nearest 32 mined, 8 counted
    census, mined = mine_series(repo, [sha] * 40)
    assert census.truncated_commits == 8
    assert len(mined) == TRAJECTORY_MINING_MAX
    census2, _ = mine_series(repo, [sha, sha])
    assert census2.truncated_commits == 0
