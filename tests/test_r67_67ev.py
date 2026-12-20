"""Pins for the round-67 evidence-fold / submodule-populate batch.

Synthetic shapes only: repo-derived text arrives in this codebase
decoded with surrogateescape, so a lone surrogate can ride in a
promoted rule's pattern or an evidence record's subject path — and an
artifact writer must never raise at its strict utf-8 handle. The
JSON escape (the experience store's choice) keeps the file pure ASCII
and any reader reads it. The submodule pins build tiny synthetic git
repositories (a bare 'remote', a superproject of the archived shape)
and drive the module's own populate path over them."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from capybase.evidence_fabric import (
    CLASS_DIRECT_OBSERVATION,
    POLARITY_SUPPORT,
    EntityRef,
    EvidenceRecord,
    Fabric,
)
from capybase.mining import RegistryEntry, RuleRegistry
from capybase import submodule_content as sc

SURROGATE = "\udcff"  # a lone low surrogate, as surrogateescape emits

GITENV = {**os.environ,
          "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
          "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
          "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "protocol.file.allow=always",
         *args],
        capture_output=True, text=True, check=check, env=GITENV)


def _remote(tmp: Path, name: str, files: dict) -> tuple[Path, str]:
    """A bare 'remote' holding one commit over the given files."""
    work = tmp / f"{name}-src"
    work.mkdir()
    _git(work, "init", "-q")
    for rel, text in files.items():
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    _git(work, "add", "-A")
    _git(work, "commit", "-qm", name)
    sha = _git(work, "rev-parse", "HEAD").stdout.strip()
    bare = tmp / f"{name}.git"
    _git(tmp, "clone", "-q", "--bare", str(work), str(bare))
    return bare, sha


def _case_repo(tmp: Path, declared: dict) -> Path:
    """A superproject of the ARCHIVED shape: .gitmodules declares the
    paths but the index holds no gitlinks, and each declared path is
    an empty directory."""
    repo = tmp / "case"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitmodules").write_text("".join(
        f'[submodule "{p}"]\n\tpath = {p}\n\turl = local\n'
        for p in declared))
    _git(repo, "add", ".gitmodules")
    _git(repo, "commit", "-qm", "case")
    for p in declared:
        (repo / p).mkdir(parents=True)
    return repo


def _exclude_path(repo: Path) -> Path:
    gitdir = _git(repo, "rev-parse",
                  "--absolute-git-dir").stdout.strip()
    return Path(gitdir) / "info" / "exclude"


def test_registry_append_ascii_escapes_a_surrogated_pattern(tmp_path):
    reg = RuleRegistry(tmp_path / "rules.jsonl")
    entry = RegistryEntry(
        pattern_old=f"call_{SURROGATE}helper(x)",
        pattern_new=f"call_{SURROGATE}helper_impl(x)",
        mechanism="rename", support=2, consistency=1.0)
    reg.append(entry)
    raw = (tmp_path / "rules.jsonl").read_bytes()
    raw.decode("ascii")  # the file is pure ASCII, any reader reads it
    line = json.loads(raw.decode("ascii"))
    assert line["pattern_old"] == f"call_{SURROGATE}helper(x)"
    loaded = reg.load()
    assert loaded and loaded[0].pattern_old == f"call_{SURROGATE}helper(x)"


def test_fabric_save_ascii_escapes_a_surrogated_subject(tmp_path):
    fab = Fabric()
    fab.observe(EvidenceRecord(
        id="rec-1", producer="probe",
        subjects=(EntityRef("file", f"src/{SURROGATE}mod.py"),),
        assertion="the module moved", polarity=POLARITY_SUPPORT,
        evidence_class=CLASS_DIRECT_OBSERVATION))
    path = tmp_path / "fabric.json"
    fab.save(path)
    raw = path.read_bytes()
    raw.decode("ascii")  # the file is pure ASCII, any reader reads it
    d = json.loads(raw.decode("ascii"))
    assert d["records"][0]["subjects"] == [f"file:src/{SURROGATE}mod.py"]


def test_a_failed_extraction_removes_the_exclude_rule_it_added(
        tmp_path):
    """(fails pre-fix): populate excludes the target path BEFORE the
    extraction writes, and the extraction's own rollback removed the
    tree only — after a failed extraction (a torn archive, a wall)
    the content was gone and the info/exclude rule stayed for the
    life of the case repository, so anything later created under the
    path was invisible to `git status` and skipped by `git add .`
    with no error anywhere. The rule `_hide` added must go with the
    content it was written for; a rule that was already there stays."""
    bare, sha = _remote(tmp_path, "lib", {"README.md": "lib\n",
                                          "src/a.c": "int a;\n"})
    repo = _case_repo(tmp_path, declared={"ext/lib"})
    target = repo / "ext" / "lib"
    target.chmod(0o500)          # the extraction cannot write: a wall
    exclude = _exclude_path(repo)
    assert not exclude.exists() or b"/ext/lib/" not in exclude.read_bytes()

    res = sc.populate(repo, [sc.Gitlink("ext/lib", sha, str(bare))],
                      cache_dir=tmp_path / "cache", min_free_bytes=0,
                      allow_local_urls=True)
    assert [p for p, _why in res.declined] == ["ext/lib"]
    assert res.populated == []
    assert list(target.iterdir()) == []      # the content is gone
    # the rule went with it: the path reads as untracked again
    assert not exclude.exists() or b"/ext/lib/" not in exclude.read_bytes(), (
        "the failed extraction left its hide line behind")
    target.chmod(0o700)          # the wall was only for the extraction
    (target / "late.txt").write_text("later work\n")
    st = _git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    assert "?? ext/lib/late.txt" in st.stdout, (
        "content created under the failed path stays invisible to git")


def test_a_write_leg_failure_declines_the_link_and_keeps_the_round(
        tmp_path, monkeypatch):
    """(fails pre-fix): populate's fetch leg catches OSError and the
    subprocess errors and declines with a reason — a failure there is
    a structured decline, the link is recorded and the later links
    still run. The write leg is the same failure class (a disk that
    fills between the free-space check and the write, one hung
    ls-files) and it raised out of populate, letting the harness's
    blanket net replace the module's whole outcome: no rebuild, no
    per-link reasons, a round count of zero where a fetch had
    succeeded. The write leg declines like the fetch leg.

    The failed write is the extraction's. The marker that records the
    link is no longer a stand-in: the content is the population, and a
    marker that could not be written is a note on the result."""
    a_bare, a_sha = _remote(tmp_path, "alpha", {"a.txt": "a\n"})
    b_bare, b_sha = _remote(tmp_path, "beta", {"b.txt": "b\n"})
    repo = _case_repo(tmp_path, declared={"ext/alpha", "ext/beta"})
    orig = sc._extract

    def _extract(cache, sha, repo, rel, deadline):
        if rel == "ext/alpha":
            raise OSError("no space left on device")
        return orig(cache, sha, repo, rel, deadline)

    monkeypatch.setattr(sc, "_extract", _extract)
    res = sc.populate(
        repo, [sc.Gitlink("ext/alpha", a_sha, str(a_bare)),
               sc.Gitlink("ext/beta", b_sha, str(b_bare))],
        cache_dir=tmp_path / "cache", min_free_bytes=0,
        allow_local_urls=True)
    assert [p for p, _why in res.declined] == ["ext/alpha"]
    assert "OSError" in dict(res.declined)["ext/alpha"]
    assert res.populated == ["ext/beta"]   # the later link still ran


def _populate_one(tmp_path, repo):
    """Populate one link, `ext/lib`, over a bare 'remote' under ``tmp_path``."""
    bare, sha = _remote(tmp_path, "lib", {"README.md": "lib\n"})
    return bare, sha, sc.populate(
        repo, [sc.Gitlink("ext/lib", sha, str(bare))],
        cache_dir=tmp_path / "cache", min_free_bytes=0,
        allow_local_urls=True)


def test_a_raised_write_leg_takes_its_exclude_rule_down(tmp_path):
    """The target is absent and its parent is read-only: the exclude rule
    is appended before the write, and then the extraction's mkdir raises.
    The except declined the link and left the rule in info/exclude for the
    life of the case repository — content later created under the path was
    invisible to `git status` and skipped by `git add`, with no error
    anywhere. The rule goes down when the content never landed; a write
    whose content did land keeps its rule."""
    repo = _case_repo(tmp_path, declared={})
    (repo / "ext").mkdir()
    (repo / "ext").chmod(0o500)        # the parent: mkdir will be refused
    exclude = _exclude_path(repo)
    try:
        _bare, _sha, res = _populate_one(tmp_path, repo)
        why = dict(res.declined)["ext/lib"]
    finally:
        (repo / "ext").chmod(0o700)    # the wall was only for the write
    assert res.populated == []
    assert why.startswith("write failed: PermissionError"), why
    assert not exclude.exists() or b"/ext/lib/" not in exclude.read_bytes(), (
        "a declined write left its hide line behind")
    (repo / "ext" / "lib").mkdir()     # later work under the same path
    (repo / "ext" / "lib" / "late.txt").write_text("later work\n")
    st = _git(repo, "status", "--porcelain=v1", "--untracked-files=all")
    assert "?? ext/lib/late.txt" in st.stdout


def test_a_hung_tripwire_snapshot_answers_that_it_cannot_run(
        tmp_path, monkeypatch):
    """The tripwire snapshots the tree before and after the writes through
    local git. Both calls stood outside every guard: one hung `git status`
    raised out of populate, the harness's blanket net replaced the module's
    whole outcome — no rebuild, no per-link reasons — and a fetch that had
    succeeded counted for nothing. A snapshot that fails leaves the writes'
    outcome standing; the tripwire says it could not run."""
    repo = _case_repo(tmp_path, declared={"ext/lib"})
    hung = subprocess.TimeoutExpired(["git", "status"], timeout=1)

    def _before(repo, links):
        raise hung

    monkeypatch.setattr(sc, "_snapshot", _before)
    _bare, _sha, res = _populate_one(tmp_path, repo)
    assert res.populated == ["ext/lib"]           # the writes' outcome stands
    assert "could not run" in res.tripwire and "TimeoutExpired" in res.tripwire

    real = sc._snapshot
    calls = []

    def _after(repo, links):
        calls.append(1)
        if len(calls) > 1:
            raise hung
        return real(repo, links)

    (tmp_path / "second").mkdir()
    repo2 = _case_repo(tmp_path / "second", declared={"ext/lib"})
    monkeypatch.setattr(sc, "_snapshot", _after)
    _bare, _sha, res2 = _populate_one(tmp_path / "second", repo2)
    assert res2.populated == ["ext/lib"]
    assert "could not run" in res2.tripwire and "TimeoutExpired" in res2.tripwire


def test_a_nested_scan_failure_is_no_failed_write(tmp_path, monkeypatch):
    """The content landed and was recorded; only the scan of the links
    nested inside it failed. The path then stood in both `populated` and
    `declined`, under a reason naming a write that succeeded."""
    repo = _case_repo(tmp_path, declared={"ext/lib"})

    def _nested(*_a, **_k):
        raise OSError("nested listing unreadable")

    monkeypatch.setattr(sc, "_nested", _nested)
    _bare, _sha, res = _populate_one(tmp_path, repo)
    assert not ("ext/lib" in res.declined and "ext/lib" in res.populated), (
        res.populated, res.declined)
    assert not [why for path, why in res.declined
                if path == "ext/lib" and why.startswith("write failed")], (
        res.declined)
    assert res.tripwire == "", res.tripwire


_real_git_dir = sc._git_dir


def _raises(message):
    def _fn(*_a, **_k):
        raise OSError(message)
    return _fn


def test_a_nested_scan_failure_leaves_the_link_populated(tmp_path, monkeypatch):
    """The content landed and was recorded; only the scan of the links
    nested inside it failed. The link then counted as not populated, and
    the rounds loop — which ends on a round that populated nothing —
    stopped without the rebuild the landed content asked for. The link
    is populated; the scan's failure rides a record of its own."""
    repo = _case_repo(tmp_path, declared={"ext/lib"})
    monkeypatch.setattr(sc, "_nested", _raises("nested listing unreadable"))
    bare, sha = _remote(tmp_path, "lib", {"README.md": "lib\n"})
    rebuilds: list = []

    def _rebuild():
        rebuilds.append(1)
        return True, "", object()

    out = sc.populate_rounds(
        repo, "make: git submodule update --init",
        [sc.Gitlink("ext/lib", sha, str(bare))], _rebuild,
        cache_dir=tmp_path / "cache", min_free_bytes=0,
        allow_local_urls=True)
    assert rebuilds == [1] and out.ok is True
    assert out.diag["populated"] == 1 and out.diag["declined"] == 0
    assert [path for path, _why in out.diag["nested_unreadable"]] == [
        "ext/lib"]
    assert "nested listing unreadable" in out.diag["nested_unreadable"][0][1]


def test_a_repository_read_that_raises_declines_instead_of_raising(
        tmp_path, monkeypatch):
    """populate reads the repository's git directory at entry and each
    link's target in its planning loop, both outside every guard. A
    raise there — a git that cannot be spawned — raised out of populate,
    and the harness's blanket net replaced the module's whole outcome:
    no per-link reasons. Both reads decline by name, and populate still
    answers."""
    repo = _case_repo(tmp_path, declared={"ext/lib"})
    monkeypatch.setattr(sc, "_git_dir", _raises("cannot spawn git"))
    _bare, _sha, res = _populate_one(tmp_path, repo)
    assert res.populated == []
    assert [why for _p, why in res.declined] == [
        "repository unreadable: OSError: cannot spawn git"]

    monkeypatch.setattr(sc, "_git_dir", _real_git_dir)
    monkeypatch.setattr(sc, "_target_refusal", _raises("cannot spawn git"))
    (tmp_path / "second").mkdir()
    repo2 = _case_repo(tmp_path / "second", declared={"ext/lib"})
    _bare, _sha, res2 = _populate_one(tmp_path / "second", repo2)
    assert res2.populated == []
    assert dict(res2.declined)["ext/lib"] == (
        "target unreadable: OSError: cannot spawn git")
