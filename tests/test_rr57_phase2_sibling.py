"""REVIEW-REPORT-45 / Round 57 — Phase 2, the sibling-resolution
family (RR57-50/51/52, one function, one law: BYTES to the index,
never a lying record).

- RR57-52: the porcelain parses through run_git_bytes (a path never
  passes the replace-decode decoder — a non-UTF-8 sibling filename
  mangled `p`, the show failed, and the DELETION arm fired on a KEPT
  file); a rename record's ORIG_PATH tail is consumed as its
  continuation (``status -z`` emits ``XY new\\0orig\\0`` — the bare
  tail masqueraded as a status record whenever the path's first two
  chars spelled one, double-processing the sibling it names); the
  ``git add`` returncode is CHECKED (no record claims a staged
  resolution while the index stays unmerged).
- RR57-51: the deletion arm fires only on TREE-PROVEN absence — a
  kept GITLINK sibling (``git show`` refuses submodule commits,
  'fatal: bad object') is recorded ``+?``, never rm'd with a lying
  ``-`` record.
- RR57-50: the blob read rides run_git_bytes (the wall — a hung
  ``git show`` on NFS alternates stalled wall-less; same switch).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def _w(repo: Path, name, data: bytes) -> None:
    # BYTES paths for the writes: a name with a lone \xff rides
    # os.fsencode, never a pathlib str round-trip
    nb = name if isinstance(name, bytes) else os.fsencode(name)
    with open(os.path.join(os.fsencode(str(repo)), nb), "wb") as fh:
        fh.write(data)


def _git(repo: Path, *a, **kw):
    kw.setdefault("check", True)
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, **kw)


_IDS = ("-c", "user.email=t@t", "-c", "user.name=t")


def _conflicted(tmp_path, *, sibs, clean=(), case="case.py",
                human=b"human resolved\n", extra_tree_lines=(),
                parent=None):
    """A repo stopped at a real merge conflict over `case` + every
    sibling, plus `merge_sha` — the human's merge (every sibling
    resolved to `human`), built in plumbing so exotic paths (non-
    UTF-8 names, gitlinks) ride the tree by bytes. `parent` overrides
    the scratch parent (the non-UTF-8 pin needs a filesystem that
    allows bytes names — pytest's /var/tmp factory refuses them)."""
    repo = Path(tempfile.mkdtemp(
        prefix="r57sib-", dir=str(parent) if parent else str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")

    def nm(n):
        return os.fsdecode(n) if isinstance(n, bytes) else n

    _w(repo, case, b"base\n")
    for n, d in tuple(sibs) + tuple(clean):
        _w(repo, n, d)
    _git(repo, "add", "-A")
    _git(repo, *_IDS, "commit", "-qm", "base")
    _git(repo, "checkout", "-q", "-b", "up")
    _w(repo, case, b"upstream\n")
    for n, d in sibs:
        _w(repo, n, b"up " + d)
    _git(repo, "add", "-A")
    _git(repo, *_IDS, "commit", "-qm", "up")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    _w(repo, case, b"topic\n")
    for n, d in sibs:
        _w(repo, n, b"top " + d)
    _git(repo, "add", "-A")
    _git(repo, *_IDS, "commit", "-qm", "top")
    _git(repo, "merge", "up", check=False)   # stops conflicted

    def blob(data: bytes) -> str:
        r = subprocess.run(
            ["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
            input=data, capture_output=True, check=True)
        return r.stdout.decode().strip()

    lines = [f"100644 blob {blob(b'case resolved\\n')}\t{nm(case)}"]
    for n, _d in sibs:
        lines.append(f"100644 blob {blob(human)}\t{nm(n)}")
    lines.extend(extra_tree_lines)
    tr = subprocess.run(
        ["git", "-C", str(repo), "mktree", "--missing"],
        input="\n".join(lines).encode("utf-8", "surrogateescape"),
        capture_output=True, check=True)
    ms = subprocess.run(
        ["git", "-C", str(repo), *_IDS, "commit-tree",
         tr.stdout.decode().strip(), "-m", "human"],
        capture_output=True, check=True)
    return repo, ms.stdout.decode().strip()


def _unmerged(repo: Path, path: str) -> bool:
    return bool(_git(repo, "ls-files", "-u", "--", path).stdout.strip())


def test_rr57_52_non_utf8_sibling_resolves_and_stages(tmp_path):
    """The replace-decode decoder mangled a non-UTF-8 sibling's name:
    the show failed, the DELETION arm fired on a KEPT file (the rm
    then failed on the mangled name too — the sibling stayed
    unmerged, invisibly). The surrogateescape round-trip resolves and
    STAGES the human's blob; the case path stays unmerged. Built
    under /tmp: pytest's /var/tmp factory is on a filesystem that
    refuses bytes-names (EILSEQ), and the pin needs the real-world
    shape a real ext4 corpus carries."""
    from capybase.materialization import _resolve_sibling_conflicts
    name_b = b"side\xff.py"
    p = os.fsdecode(name_b)
    repo, merge_sha = _conflicted(
        tmp_path, sibs=[(name_b, b"s\n")], parent="/tmp")
    try:
        res = _resolve_sibling_conflicts(str(repo), merge_sha, "case.py")
        assert res == [p], res
        with open(os.path.join(os.fsencode(str(repo)), name_b),
                  "rb") as fh:
            assert fh.read() == b"human resolved\n"
        assert not _unmerged(repo, p)        # actually staged
        assert _unmerged(repo, "case.py")    # stays for the orchestrator
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def test_the_sibling_resolution_goes_through_the_backends_write(
        tmp_path, monkeypatch):
    """The sibling the human resolved is written from the merge's blob and
    staged. The write was in place — the open truncated the worktree
    file before a byte of the blob landed — and is the backend's now."""
    from capybase import git_backend
    from capybase.materialization import _resolve_sibling_conflicts
    landed: list[str] = []
    real = git_backend.os.replace
    monkeypatch.setattr(git_backend.os, "replace",
                        lambda s, d: (landed.append(str(d)), real(s, d))[1])
    repo, merge_sha = _conflicted(tmp_path, sibs=[("side.py", b"s\n")])
    try:
        res = _resolve_sibling_conflicts(str(repo), merge_sha, "case.py")
        assert res == ["side.py"]
        assert landed == [os.path.join(str(repo), "side.py")]
        assert (repo / "side.py").read_bytes() == b"human resolved\n"
    finally:
        shutil.rmtree(repo, ignore_errors=True)


def test_rr57_51_kept_gitlink_sibling_gets_the_loud_record(tmp_path):
    """A KEPT gitlink sibling (submodule commits live in the
    submodule's ODB — `git show` fails 'fatal: bad object' on them)
    used to fall into the deletion ELSE and get git-rm'd with a
    lying '-sibmod' record while the merge KEPT it. Tree-proven
    presence now records '+?' and leaves the entry unmerged."""
    from capybase.materialization import _resolve_sibling_conflicts
    absent = f"{7:040d}"                 # a valid-shaped absent commit
    repo, merge_sha = _conflicted(
        tmp_path, sibs=[(b"sib.py", b"s\n")],
        extra_tree_lines=[f"160000 commit {absent}\tsibmod"])
    # the rebase conflict carries sibmod as an unmerged GITLINK
    for stage in (1, 2, 3):
        subprocess.run(
            ["git", "-C", str(repo), "update-index", "--index-info"],
            input=f"160000 {stage:040d} {stage}\tsibmod\n".encode(),
            capture_output=True, check=True)
    res = _resolve_sibling_conflicts(str(repo), merge_sha, "case.py")
    assert res == ["sib.py", "+?sibmod"], res
    assert _unmerged(repo, "sibmod")     # kept, never rm'd
    assert not _unmerged(repo, "sib.py")


def test_rr57_52_failed_add_never_claims_a_staged_resolution(tmp_path):
    """The `git add` returncode is checked: a blocked index (the
    lock held) leaves the sibling honestly unmerged and UNNAMED —
    the record can never claim a staged resolution the index does
    not hold."""
    from capybase.materialization import _resolve_sibling_conflicts
    repo, merge_sha = _conflicted(tmp_path, sibs=[(b"sib.py", b"s\n")])
    (repo / ".git" / "index.lock").mkdir()   # the add cannot lock
    try:
        res = _resolve_sibling_conflicts(
            str(repo), merge_sha, "case.py")
    finally:
        shutil.rmtree(repo / ".git" / "index.lock")
    assert res == [], res
    assert _unmerged(repo, "sib.py")     # the index tells the truth


def test_rr57_52_rename_tail_is_a_continuation_not_a_record(tmp_path):
    """``status -z`` emits a rename as TWO NUL tokens — the record
    and its ORIG_PATH tail. A tail whose first chars spell an
    unmerged code masqueraded as its own record: the sibling it
    named was processed TWICE (a duplicate resolution record from a
    phantom). The tail is consumed as its record's continuation."""
    from capybase.materialization import _resolve_sibling_conflicts
    repo, merge_sha = _conflicted(
        tmp_path, sibs=[(b"sib_real", b"sb\n")],
        clean=[(b"UU sib_real", b"clean\n")])
    _git(repo, "mv", "UU sib_real", "zz_moved")   # R + tail in -z
    res = _resolve_sibling_conflicts(str(repo), merge_sha, "case.py")
    assert res == ["sib_real"], res       # once, never the phantom twin
