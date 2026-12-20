"""TRIAL-R41-FORENSICS fix 14: SAFE SUBMODULE INIT for materialized
case trees (capybase.submodule_content + the harness prepare retry).

The user's law: run submodule init when the build calls for it, and
never lose work that may live in a local submodule. The fixture builds
a superproject whose declared submodules sit in every state a real
tree can hold them — absent, empty, an INITIALIZED checkout carrying a
local commit plus uncommitted and untracked work, and an uninitialized
path holding someone's files — and the pins prove the population fills
exactly the first two and leaves the others byte-identical. The
characterization pin shows the hazard the module refuses: the
porcelain `git submodule update --init` with no pathspec moves the
initialized checkout's HEAD off its local commit."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

from capybase import submodule_content as sc

REPO = Path(__file__).resolve().parent.parent

ENV = {**os.environ,
       "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git(cwd, *args, check=True):
    return subprocess.run(
        ["git", "-C", str(cwd), "-c", "protocol.file.allow=always",
         "-c", "init.defaultBranch=main", *args],
        capture_output=True, text=True, check=check, env=ENV)


def _remote(tmp: Path, name: str, files: dict, nested=None):
    """A bare 'remote' holding one commit; ``nested``: (path, bare, sha)
    gitlinks the commit itself declares."""
    work = tmp / f"{name}-src"
    work.mkdir()
    _git(work, "init", "-q")
    for rel, text in files.items():
        p = work / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    if nested:
        gm = "".join(f'[submodule "{p}"]\n\tpath = {p}\n\turl = {b}\n'
                     for p, b, _s in nested)
        (work / ".gitmodules").write_text(gm)
    _git(work, "add", "-A")
    for p, _b, s in nested or ():
        _git(work, "update-index", "--add", "--cacheinfo", f"160000,{s},{p}")
    _git(work, "commit", "-qm", name)
    sha = _git(work, "rev-parse", "HEAD").stdout.strip()
    bare = tmp / f"{name}.git"
    _git(tmp, "clone", "-q", "--bare", str(work), str(bare))
    return bare, sha


def _superproject(tmp: Path, subs, *, gitlinks=True):
    """``subs``: [(path, bare, sha)]. With gitlinks=False the tree is the
    ARCHIVED shape: .gitmodules but no gitlinks in the index."""
    sup = tmp / "super"
    sup.mkdir()
    _git(sup, "init", "-q")
    (sup / "top.txt").write_text("top\n")
    (sup / ".gitmodules").write_text("".join(
        f'[submodule "{p}"]\n\tpath = {p}\n\turl = {b}\n'
        for p, b, _s in subs))
    _git(sup, "add", "top.txt", ".gitmodules")
    if gitlinks:
        for p, _b, s in subs:
            _git(sup, "update-index", "--add", "--cacheinfo",
                 f"160000,{s},{p}")
    _git(sup, "commit", "-qm", "super")
    return sup


@pytest.fixture
def world(tmp_path):
    lib_bare, lib_sha = _remote(tmp_path, "lib", {
        "README.md": "lib readme\n", "src/a.c": "int a;\n"})
    work_bare, work_sha = _remote(tmp_path, "work", {"w.txt": "base\n"})
    user_bare, user_sha = _remote(tmp_path, "user", {"u.txt": "x\n"})
    subs = [("ext/fresh", lib_bare, lib_sha),
            ("ext/empty", lib_bare, lib_sha),
            ("ext/work", work_bare, work_sha),
            ("ext/userfiles", user_bare, user_sha)]
    sup = _superproject(tmp_path, subs)
    # a checkout creates empty directories for uninitialized gitlinks
    (sup / "ext" / "empty").mkdir(parents=True)
    # an INITIALIZED checkout with a local commit (detached, ahead of
    # the recorded one), an uncommitted edit and an untracked file
    _git(sup, "submodule", "init", "--", "ext/work")
    _git(sup, "clone", "-q", str(work_bare), "ext/work")
    w = sup / "ext" / "work"
    _git(w, "checkout", "-q", "--detach", work_sha)
    (w / "w.txt").write_text("local commit\n")
    _git(w, "commit", "-qam", "local work")
    local_head = _git(w, "rev-parse", "HEAD").stdout.strip()
    (w / "w.txt").write_text("uncommitted edit\n")
    (w / "scratch.txt").write_text("untracked notes\n")
    # an uninitialized path that holds someone's files
    (sup / "ext" / "userfiles").mkdir(parents=True)
    (sup / "ext" / "userfiles" / "mine.txt").write_text("keep me\n")
    links = sc.read_gitlinks(sup)
    return {"sup": sup, "links": links, "lib_sha": lib_sha,
            "work_sha": work_sha, "local_head": local_head,
            "cache": tmp_path / "cache", "tmp": tmp_path}


def _work_state(sup: Path):
    w = sup / "ext" / "work"
    return (_git(w, "rev-parse", "HEAD").stdout.strip(),
            _git(w, "status", "--porcelain=v1",
                 "--untracked-files=all").stdout,
            (w / "w.txt").read_text(), (w / "scratch.txt").read_text())


def test_porcelain_update_without_pathspec_orphans_a_local_commit(tmp_path):
    """CHARACTERIZATION — why the module never invokes the porcelain:
    `git submodule update --init` (no pathspec, the documented recipe)
    moves an initialized checkout's HEAD off its local commit to the
    recorded one, and the local commit is then reachable from no ref
    (the reflog alone). The same checkout under ``populate`` keeps its
    HEAD (the next pin)."""
    lib_bare, lib_sha = _remote(tmp_path, "lib", {"README.md": "x\n"})
    work_bare, work_sha = _remote(tmp_path, "work", {"w.txt": "base\n"})
    sup = _superproject(tmp_path, [("ext/work", work_bare, work_sha),
                                   ("ext/fresh", lib_bare, lib_sha)])
    _git(sup, "submodule", "init", "--", "ext/work")
    _git(sup, "clone", "-q", str(work_bare), "ext/work")
    w = sup / "ext" / "work"
    _git(w, "checkout", "-q", "--detach", work_sha)
    (w / "w.txt").write_text("local commit\n")
    _git(w, "commit", "-qam", "local work")
    local = _git(w, "rev-parse", "HEAD").stdout.strip()
    keep = tmp_path / "populate-copy"
    shutil.copytree(sup, keep, symlinks=True)
    _git(sup, "submodule", "update", "--init")
    assert _git(w, "rev-parse", "HEAD").stdout.strip() != local
    assert _git(w, "branch", "-a", "--contains", local,
                check=False).stdout.strip() == ""
    res = sc.populate(keep, sc.read_gitlinks(keep),
                      cache_dir=tmp_path / "cache", min_free_bytes=0,
                      allow_local_urls=True)
    assert res.populated == ["ext/fresh"] and res.tripwire == ""
    assert _git(keep / "ext" / "work", "rev-parse",
                "HEAD").stdout.strip() == local


def test_population_leaves_every_existing_state_exactly_as_found(world):
    """The local-work law: the explicit demand fills ext/fresh (absent)
    and ext/empty (empty) with the recorded commit's content; the
    initialized checkout keeps its local commit, its uncommitted edit
    and its untracked file; the user's files stay alone — and the
    tripwire sees no change."""
    sup = world["sup"]
    before_work = _work_state(sup)
    trigger, demand = sc.demanded(
        "CMake Error at CMakeLists.txt:59 (message):\n  Submodules are "
        "not initialized.  Run\n\n  \tgit submodule update --init\n",
        world["links"], sup)
    assert trigger == "explicit"
    assert sorted(lk.path for lk in demand) == ["ext/empty", "ext/fresh"]
    res = sc.populate(sup, world["links"], cache_dir=world["cache"],
                      min_free_bytes=0, allow_local_urls=True)
    assert sorted(res.populated) == ["ext/empty", "ext/fresh"]
    assert res.tripwire == ""
    left = dict(res.left_alone)
    assert left["ext/work"].startswith("an initialized checkout")
    assert left["ext/userfiles"].startswith("not empty")
    for p in ("ext/fresh", "ext/empty"):
        assert (sup / p / "README.md").read_text() == "lib readme\n"
        assert (sup / p / "src" / "a.c").read_text() == "int a;\n"
    assert _work_state(sup) == before_work
    assert sorted(os.listdir(sup / "ext" / "userfiles")) == ["mine.txt"]
    assert (sup / "ext" / "userfiles" / "mine.txt").read_text() == "keep me\n"
    # the populated content is invisible to git (under its gitlink) and
    # can never enter a commit: after `git add -A` the populated paths
    # are still the recorded gitlinks with nothing staged beneath them
    st = _git(sup, "status", "--porcelain=v1", "--ignore-submodules=all")
    assert st.stdout == ""
    _git(sup, "add", "-A")
    staged = _git(sup, "ls-files", "-s", "--", "ext/fresh", "ext/empty").stdout
    assert sorted(staged.splitlines()) == sorted(
        f"160000 {world['lib_sha']} 0\t{p}" for p in ("ext/empty", "ext/fresh"))
    # and the cache is a BARE repository holding the pinned commit
    caches = [p for p in world["cache"].iterdir() if p.suffix == ".git"]
    assert caches and all(
        _git(c, "rev-parse", "--is-bare-repository").stdout.strip() == "true"
        for c in caches)


def test_archived_tree_reads_gitlinks_from_the_source_and_hides_content(
        world, tmp_path):
    """The flattened (git archive) shape: no gitlinks in the index —
    they come from the archived commit in the source repo; the written
    directory is excluded BEFORE content lands, so it never reads as
    untracked."""
    src = world["sup"]
    flat = tmp_path / "flat"
    flat.mkdir()
    _git(flat, "init", "-q")
    shutil.copy(src / ".gitmodules", flat / ".gitmodules")
    (flat / "top.txt").write_text("top\n")
    _git(flat, "add", "-A")
    _git(flat, "commit", "-qm", "flat")
    assert sc.read_gitlinks(flat) == []
    links = sc.read_gitlinks(flat, source=src, treeish="HEAD")
    by = {lk.path: lk for lk in links}
    assert by["ext/fresh"].sha == world["lib_sha"]
    assert by["ext/fresh"].url.endswith("lib.git")
    res = sc.populate(flat, [by["ext/fresh"]], cache_dir=world["cache"],
                      min_free_bytes=0, allow_local_urls=True)
    assert res.populated == ["ext/fresh"] and res.tripwire == ""
    assert (flat / "ext" / "fresh" / "README.md").exists()
    assert _git(flat, "status", "--porcelain=v1").stdout == ""
    assert "/ext/fresh/" in (flat / ".git" / "info" / "exclude").read_text()
    index_before = _git(flat, "ls-files", "-s").stdout
    _git(flat, "add", "-A")
    assert _git(flat, "ls-files", "-s").stdout == index_before


def test_demand_is_only_what_the_failure_asks_for(world):
    sup, links = world["sup"], world["links"]
    # a failure naming one submodule's path asks for that one alone
    trig, dem = sc.demanded(
        'CMake Error at CMakeLists.txt:12 (add_subdirectory):\n  '
        f'add_subdirectory given source "{sup}/ext/fresh" which is not '
        "an existing directory.", links, sup)
    assert trig == "path" and [lk.path for lk in dem] == ["ext/fresh"]
    # an unrelated failure asks for nothing; neither does a success
    assert sc.demanded("error: 'foo' undeclared", links, sup) == ("", [])
    assert sc.demanded("", links, sup) == ("", [])
    # a path PREFIX is not a mention (ext/fresh-cmake is another dir)
    assert sc.demanded("ext/fresh-cmake/CMakeLists.txt: error",
                       links, sup) == ("", [])
    # an initialized checkout or a non-empty path is never demanded
    trig, dem = sc.demanded("git submodule update --init", links, sup)
    assert {lk.path for lk in dem} == {"ext/fresh", "ext/empty"}


def test_urls_are_network_only():
    for bad in ("file:///etc", "/abs/path", "../rel", "ext::sh -c id",
                "-uhttps://x/y", "https://x/y\nz", "",
                "git@-oProxyCommand:x", "ssh://-oProxyCommand/x",
                "https://-x/y", "git@host:-x"):
        assert sc.vet_url(bad) != "", bad
    for good in ("https://github.com/ClickHouse/zstd",
                 "git@github.com:org/x.git", "ssh://git@host/x.git",
                 "ssh://git@host:2222/x.git", "git://host/x"):
        assert sc.vet_url(good) == "", good
    assert sc.vet_url("/abs/path", allow_local=True) == ""
    assert sc.vet_url("file:///abs", allow_local=True) != ""


def test_a_path_is_named_only_as_this_repos_path(world, tmp_path):
    """A bare top-level submodule `lib` is not named by `/usr/lib/...`
    (a linker line), nor by another tree's `.../lib`; it IS named by
    this repo's absolute path or by the repo-relative path alone."""
    sup = world["sup"]
    lib = sc.Gitlink("lib", world["lib_sha"], "https://h/o/lib.git")
    for noise in ("/usr/bin/ld: cannot find -lfoo in /usr/lib/gcc/x86_64",
                  "/opt/other/lib/x.h: No such file or directory"):
        assert sc.demanded(noise, [lib], sup) == ("", []), noise
    for named in (f"fatal error: {sup}/lib/x.h: No such file",
                  "CMake Error: add_subdirectory given source \"lib\"",
                  "make: *** lib/Makefile: No such file or directory"):
        trig, dem = sc.demanded(named, [lib], sup)
        assert trig == "path" and dem == [lib], named


def test_a_globbing_path_is_matched_literally(world):
    """`ext/a[b]` is a NAME. Tracked content under it (its worktree copy
    deleted, so only the index knows) refuses the target; a tracked
    sibling FILE `ext/ab` — the one path the GLOB reading of `ext/a[b]`
    matches — does not (git tries a pathspec literally first, so the
    glob reading only ever adds false refusals)."""
    sup = world["sup"]
    sib = sup / "ext" / "ab"
    sib.parent.mkdir(parents=True, exist_ok=True)
    sib.write_text("sibling\n")
    _git(sup, "add", "--", "ext/ab")
    _git(sup, "commit", "-qm", "a sibling the glob would match")
    link = sc.Gitlink("ext/a[b]", world["lib_sha"],
                      str(world["tmp"] / "lib.git"))
    res = sc.populate(sup, [link], cache_dir=world["cache"],
                      min_free_bytes=0, allow_local_urls=True)
    assert res.populated == ["ext/a[b]"] and res.tripwire == ""
    assert sib.read_text() == "sibling\n"
    other = sup / "ext" / "c[d]"
    other.mkdir(parents=True)
    (other / "t.txt").write_text("tracked\n")
    _git(sup, "add", "--", "ext/c[d]/t.txt")
    _git(sup, "commit", "-qm", "tracked under a bracket path")
    (other / "t.txt").unlink()
    other.rmdir()
    res = sc.populate(sup, [sc.Gitlink("ext/c[d]", link.sha, link.url)],
                      cache_dir=world["cache"], min_free_bytes=0,
                      allow_local_urls=True)
    assert res.populated == []
    assert res.left_alone == [("ext/c[d]", "tracked content under the "
                                           "path — left as found")]
    assert not other.exists()


def test_the_tripwire_watches_tracked_content_beneath_a_written_path(
        world, monkeypatch):
    """The second line of defense: with the target refusal disabled (a
    regression), extracting over a tracked-but-deleted README.md
    rewrites it — only the written path's OWN status line is exempt, so
    the tripwire names the tracked file beneath it."""
    sup = world["sup"]
    d = sup / "ext" / "a[b]"
    d.mkdir(parents=True)
    (d / "README.md").write_text("tracked\n")
    _git(sup, "add", "--", "ext/a[b]/README.md")
    _git(sup, "commit", "-qm", "tracked under a bracket path")
    (d / "README.md").unlink()
    d.rmdir()
    monkeypatch.setattr(sc, "_target_refusal", lambda repo, rel: "")
    link = sc.Gitlink("ext/a[b]", world["lib_sha"],
                      str(world["tmp"] / "lib.git"))
    res = sc.populate(sup, [link], cache_dir=world["cache"],
                      min_free_bytes=0, allow_local_urls=True)
    assert "ext/a[b]/README.md" in res.tripwire


def _refusing_server(monkeypatch):
    """The by-commit fetch is refused (an old upload-pack's `not our
    ref`); every other fetch runs for real. Records each fetch's extra
    args — a history download would show up there."""
    real = sc._fetch
    seen = []

    def fetch(cache, url, refspecs, extra, deadline, allow_local):
        seen.append((list(refspecs), list(extra)))
        source = refspecs[0].lstrip("+").split(":")[0]
        if not source.startswith("refs/"):
            return subprocess.CompletedProcess(
                [], 128, b"", b"fatal: remote error: upload-pack: not our ref")
        return real(cache, url, refspecs, extra, deadline, allow_local)

    monkeypatch.setattr(sc, "_fetch", fetch)
    return seen


def test_a_refusing_server_is_asked_for_the_tag_at_depth_one(
        tmp_path, monkeypatch):
    """A server that refuses fetch-by-commit: the commit a tag points at
    is fetched through that tag, still at depth 1."""
    work = tmp_path / "w"
    work.mkdir()
    _git(work, "init", "-q")
    (work / "a").write_text("1\n")
    _git(work, "add", "a")
    _git(work, "commit", "-qm", "one")
    pinned = _git(work, "rev-parse", "HEAD").stdout.strip()
    _git(work, "tag", "-a", "v1", "-m", "v1")
    (work / "a").write_text("2\n")
    _git(work, "commit", "-qam", "two")
    bare = tmp_path / "r.git"
    _git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    seen = _refusing_server(monkeypatch)
    cache, why = sc.ensure_commit(tmp_path / "cache", str(bare), pinned,
                                  deadline=time.monotonic() + 120,
                                  min_free_bytes=0, allow_local=True)
    assert why == "" and cache is not None
    assert [r for r, _e in seen] == [[f"+{pinned}:refs/capybase/pin/{pinned}"],
                                     [f"+refs/tags/v1:refs/capybase/pin/{pinned}"]]
    assert all(e == ["--depth=1"] for _r, e in seen)


def test_a_refusing_server_without_a_ref_at_the_commit_declines(
        tmp_path, monkeypatch):
    """No branch or tag tip is the pinned commit: an honest decline,
    never a history download."""
    work = tmp_path / "w"
    work.mkdir()
    _git(work, "init", "-q")
    (work / "a").write_text("1\n")
    _git(work, "add", "a")
    _git(work, "commit", "-qm", "one")
    pinned = _git(work, "rev-parse", "HEAD").stdout.strip()
    (work / "a").write_text("2\n")
    _git(work, "commit", "-qam", "two")
    bare = tmp_path / "r.git"
    _git(tmp_path, "clone", "-q", "--bare", str(work), str(bare))
    seen = _refusing_server(monkeypatch)
    cache, why = sc.ensure_commit(tmp_path / "cache", str(bare), pinned,
                                  deadline=time.monotonic() + 120,
                                  min_free_bytes=0, allow_local=True)
    assert cache is None
    assert "no branch or tag points at it" in why
    assert len(seen) == 1 and seen[0][1] == ["--depth=1"]


def test_relative_urls_resolve_against_the_superproject_remote():
    base = "https://github.com/ClickHouse/ClickHouse.git"
    assert sc.resolve_url("../zstd.git", base) == \
        "https://github.com/ClickHouse/zstd.git"
    assert sc.resolve_url("./x", base) == \
        "https://github.com/ClickHouse/ClickHouse.git/x"
    assert sc.resolve_url("../y.git", "git@github.com:org/repo.git") == \
        "git@github.com:org/y.git"
    assert sc.resolve_url("../y.git", "") == ""
    assert sc.resolve_url("https://a/b", base) == "https://a/b"


def test_the_free_space_floor_declines_before_any_write(world, monkeypatch):
    monkeypatch.setattr(sc, "_free_bytes", lambda _p: 0)
    sup = world["sup"]
    res = sc.populate(sup, world["links"], cache_dir=world["cache"],
                      allow_local_urls=True)
    assert res.populated == []
    assert all("low disk" in why for _p, why in res.declined)
    assert not (sup / "ext" / "fresh").exists()
    assert os.listdir(sup / "ext" / "empty") == []


def test_the_tree_floor_holds_even_when_the_cache_has_room(world,
                                                            monkeypatch):
    """The two filesystems are guarded separately: objects may land in
    a roomy cache while the TREE's floor still refuses the extraction."""
    sup = world["sup"]
    tree = str(sup.resolve())
    monkeypatch.setattr(
        sc, "_free_bytes",
        lambda p: 0 if str(Path(p).resolve()).startswith(tree) else 1 << 50)
    res = sc.populate(sup, world["links"], cache_dir=world["cache"],
                      allow_local_urls=True)
    assert res.populated == []
    assert {p for p, why in res.declined if "at the tree" in why} == \
        {"ext/fresh", "ext/empty"}
    assert not (sup / "ext" / "fresh").exists()
    assert any(world["cache"].iterdir())


def test_a_failed_extraction_removes_only_what_it_wrote(world, monkeypatch):
    sup = world["sup"]
    real = tarfile.TarFile.extractall

    def _half(self, path=".", *a, **k):
        Path(path, "partial.txt").write_text("half")
        raise OSError("disk went away")

    monkeypatch.setattr(tarfile.TarFile, "extractall", _half)
    fresh = next(lk for lk in world["links"] if lk.path == "ext/fresh")
    empty = next(lk for lk in world["links"] if lk.path == "ext/empty")
    res = sc.populate(sup, [fresh, empty], cache_dir=world["cache"],
                      min_free_bytes=0, allow_local_urls=True)
    monkeypatch.setattr(tarfile.TarFile, "extractall", real)
    assert res.populated == [] and len(res.declined) == 2
    # the absent target is gone again; the pre-existing empty one is
    # empty again; the neighbours were never touched
    assert not (sup / "ext" / "fresh").exists()
    assert (sup / "ext" / "empty").is_dir()
    assert os.listdir(sup / "ext" / "empty") == []
    assert (sup / "ext" / "userfiles" / "mine.txt").read_text() == "keep me\n"


def test_the_tripwire_names_a_changed_checkout(world, monkeypatch):
    """A regression that touched existing content is REPORTED: the
    extraction stub rewrites ext/work's ALREADY-modified file (its ` M`
    never changes — only a content mark sees it) and adds a file to the
    user's directory (invisible to git under its gitlink)."""
    sup = world["sup"]
    real = sc._extract

    def _leaky(cache, sha, repo, rel, deadline):
        (sup / "ext" / "work" / "w.txt").write_text("clobbered\n")
        (sup / "ext" / "userfiles" / "stray.o").write_text("x")
        return real(cache, sha, repo, rel, deadline)

    monkeypatch.setattr(sc, "_extract", _leaky)
    fresh = next(lk for lk in world["links"] if lk.path == "ext/fresh")
    res = sc.populate(sup, [fresh], cache_dir=world["cache"],
                      watch=world["links"], min_free_bytes=0,
                      allow_local_urls=True)
    assert "ext/work" in res.tripwire and "ext/userfiles" in res.tripwire


def test_a_target_inside_an_existing_checkout_is_never_written(world):
    """A declared path BENEATH an initialized checkout belongs to that
    checkout's own repository — refused before any fetch."""
    sup = world["sup"]
    inner = sc.Gitlink("ext/work/vendor/x", world["lib_sha"],
                       str(world["tmp"] / "lib.git"))
    before = _work_state(sup)
    res = sc.populate(sup, [inner], cache_dir=world["cache"],
                      watch=world["links"], min_free_bytes=0,
                      allow_local_urls=True)
    assert res.populated == []
    assert res.left_alone[0][1].startswith("inside an existing checkout")
    assert not (sup / "ext" / "work" / "vendor").exists()
    assert _work_state(sup) == before and not world["cache"].exists()


def test_rounds_follow_the_failure_into_nested_submodules(tmp_path):
    """Round 1 answers the explicit demand at the top level (the
    `update --init` equivalent); the rebuilt failure names the nested
    path, round 2 fills it (the `--recursive` equivalent); the third
    build passes and the rounds stop."""
    inner_bare, inner_sha = _remote(tmp_path, "inner", {"i.h": "#define I\n"})
    outer_bare, outer_sha = _remote(
        tmp_path, "outer", {"o.c": "int o;\n"},
        nested=[("third_party/inner", inner_bare, inner_sha)])
    sup = _superproject(tmp_path, [("deps/outer", outer_bare, outer_sha)])
    builds = []

    def rebuild():
        builds.append(1)
        if not (sup / "deps/outer/third_party/inner/i.h").exists():
            return False, (f"fatal: {sup}/deps/outer/third_party/inner/i.h:"
                           " No such file or directory"), "fail"
        return True, "", "ok"

    out = sc.populate_rounds(
        sup, "Submodules are not initialized", sc.read_gitlinks(sup),
        rebuild, cache_dir=tmp_path / "cache", min_free_bytes=0,
        allow_local_urls=True)
    assert out.ok and out.rebuilt == "ok" and len(builds) == 2
    assert out.diag["rounds"] == 2 and out.diag["populated"] == 2
    assert out.diag["trigger"] == "explicit" and out.diag["tripwire"] == ""
    assert (sup / "deps/outer/o.c").exists()


def test_nothing_called_for_means_nothing_ran(world):
    out = sc.populate_rounds(world["sup"], "error: 'x' undeclared",
                             world["links"], lambda: pytest.fail("rebuilt"),
                             cache_dir=world["cache"], min_free_bytes=0,
                             allow_local_urls=True)
    assert out.diag is None and out.rebuilt is None
    assert not world["cache"].exists()


def test_harness_prepare_retries_once_the_submodules_land(world, monkeypatch):
    """The harness seat: a FAILED prepare whose output demands submodules
    gets them and re-runs; the row diag records the rounds; a prepare
    failure that demands nothing returns the original result untouched.
    RR48-21: the path insert and module binding ride monkeypatch (the
    file's only un-restored pair — both restored at teardown)."""
    monkeypatch.syspath_prepend(str(REPO / "scripts"))
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "lev_submod", REPO / "scripts" / "live_eval_realworld.py")
    lev = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "lev_submod", lev)
    spec.loader.exec_module(lev)
    sup = world["sup"]
    monkeypatch.setattr(lev, "_SUBMODULE_CACHE", world["cache"])
    monkeypatch.setattr(lev, "_SUBMODULE_MIN_FREE_GB", 0.0)
    monkeypatch.setattr(lev, "_phase_stamp", lambda *a: None)
    real_populate = sc.populate
    monkeypatch.setattr(
        sc, "populate",
        lambda *a, **k: real_populate(*a, **{**k, "allow_local_urls": True}))
    calls = []

    def fake_prepare(cmd, cwd, timeout):
        calls.append(cmd)
        ok = (Path(cwd) / "ext" / "fresh" / "README.md").exists()
        return subprocess.CompletedProcess(
            cmd, 0 if ok else 1, stdout="",
            stderr="" if ok else "Submodules are not initialized")

    monkeypatch.setattr(lev, "_run_shell_tree", fake_prepare)
    case = lev.Case.__new__(lev.Case)
    case.id = "pin-submod"
    first = fake_prepare("cmake -B build", str(sup), 1)
    got = lev._prepare_with_submodules(case, sup, None, "cmake -B build",
                                       first)
    assert got.returncode == 0 and len(calls) == 2
    diag = lev._SUBMODULE_DIAG["pin-submod"]
    assert diag["populated"] == 2 and diag["rebuilt_ok"] is True
    # nothing demanded: the original failure comes back unchanged
    case.id = "pin-submod-2"
    plain = subprocess.CompletedProcess("x", 2, stdout="", stderr="ld: oops")
    assert lev._prepare_with_submodules(case, sup, None, "x", plain) is plain
    assert "pin-submod-2" not in lev._SUBMODULE_DIAG
    # a repeat's fresh materialization drops the earlier record (a stale
    # diag would ride onto a row whose prepare never asked)
    case.id = "pin-submod"
    lev._ARCHIVE_ANCHOR["pin-submod"] = "stale"
    monkeypatch.setattr(lev, "_materialize_conflict", lambda *a, **k: None)
    lev._materialize_case(case, sup, crate_source=None)
    assert "pin-submod" not in lev._SUBMODULE_DIAG
    assert "pin-submod" not in lev._ARCHIVE_ANCHOR


def test_a_gitlink_path_that_is_not_utf8_keeps_its_bytes(tmp_path):
    """The path listings decoded with errors="replace", so a path that is
    not UTF-8 came back with U+FFFD where each raw byte had been: a key
    that matched nothing in the index, and the extraction wrote under a
    directory of that other name. The path seats decode so that every
    byte survives, and the exclude file takes the path as its bytes. Only
    index entries and one file's content are involved: no file of that
    name is created, so this holds on a UTF-8-only filesystem too."""
    sup = tmp_path / "super"
    sup.mkdir()
    _git(sup, "init", "-q")
    (sup / "top.txt").write_text("top\n")
    _git(sup, "add", "top.txt")
    _git(sup, "commit", "-qm", "base")
    sha = _git(sup, "rev-parse", "HEAD").stdout.strip()
    raw = b"ext/caf\xe9"                    # 0xE9 is latin-1, not UTF-8
    path = raw.decode("utf-8", "surrogateescape")
    _git(sup, "update-index", "--add", "--cacheinfo", f"160000,{sha},{path}")
    _git(sup, "commit", "-qm", "link")
    assert sc._index_gitlinks(sup) == [(path, sha)]
    assert sc._tree_gitlinks(sup, "HEAD") == [(path, sha)]
    assert [os.fsencode(lk.path) for lk in sc.read_gitlinks(sup)] == [raw]
    # the archived shape: no gitlink in the index, the path hidden as bytes
    _git(sup, "rm", "-q", "--cached", path)
    assert sc._index_gitlinks(sup) == []
    gitdir = sc._git_dir(sup)
    sc._hide(sup, gitdir, path)
    exclude = (gitdir / "info" / "exclude").read_bytes()
    assert b"/" + raw + b"/" in exclude.splitlines()


def test_a_marker_that_cannot_be_written_is_no_failed_write(
        world, monkeypatch, tmp_path):
    """The content is on disk and the hide rule is kept: the link is
    populated. The marker's write-and-replace is the one step after it,
    and an OSError there — a disk that fills between the checks — reached
    the write leg's handler: the link was declined as "write failed",
    left out of ``populated``, and the rounds loop ended before the
    rebuild the landing had earned. The marker has no reader; its
    failure is a note on the result."""
    sup = world["sup"]
    rounds_tree = tmp_path / "for-rounds"
    shutil.copytree(sup, rounds_tree, symlinks=True)

    def _no_space(gitdir, rel, sha):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(sc, "_record", _no_space)
    res = sc.populate(sup, world["links"], cache_dir=world["cache"],
                      min_free_bytes=0, allow_local_urls=True)
    assert sorted(res.populated) == ["ext/empty", "ext/fresh"]
    assert res.declined == []
    assert sorted(p for p, _why in res.marker_unwritten) == [
        "ext/empty", "ext/fresh"]
    assert (sup / "ext" / "fresh" / "README.md").read_text() == "lib readme\n"
    # and the rounds loop rebuilds on what landed
    out = sc.populate_rounds(
        rounds_tree,
        "CMake Error at CMakeLists.txt:59 (message):\n  Submodules are "
        "not initialized.  Run\n\n  \tgit submodule update --init\n\n",
        sc.read_gitlinks(rounds_tree), lambda: (True, "", ""),
        cache_dir=world["cache"], min_free_bytes=0, allow_local_urls=True)
    assert out.diag["rebuilt_ok"] is True
    assert sorted(p for p, _why in out.diag["marker_unwritten"]) == [
        "ext/empty", "ext/fresh"]
