"""Unit tests for corpus._realworld_build's era-aware build resolver.

Covers the (prepare, build) decision on synthetic trees (no dataset fetch
needed — that part is the corpus suite's own runner). The dir-probing
``resolve_c_build`` and the sha-probing ``resolve_c_build_at_sha`` must
agree on the same tree, and the executable-bit check on ``configure`` must
not crash on trees that HAVE a configure script (the paren regression:
``bool(path).stat()`` crashed the eval's materializer for every
configure-carrying C tree — sqlite cases failed setup instantly).
"""

from __future__ import annotations

import stat as stat_mod
import subprocess
from pathlib import Path

from corpus._realworld_build import (
    C_PREPARE_COMMANDS,
    resolve_c_build,
    resolve_c_build_at_sha,
)


def _make_tree(td: Path, *, configure: bool = False, executable: bool = True,
               configure_ac: bool = False, cmake: bool = False,
               makefile: bool = False) -> Path:
    tree = td / "tree"
    tree.mkdir()
    if cmake:
        (tree / "CMakeLists.txt").write_text("cmake_minimum_required(VERSION 3.5)\n")
    if configure_ac:
        (tree / "configure.ac").write_text("AC_INIT([x], [1])\n")
    if configure:
        f = tree / "configure"
        f.write_text("#!/bin/sh\n")
        mode = f.stat().st_mode
        f.chmod(mode | stat_mod.S_IXUSR if executable else mode & ~0o111)
    if makefile:
        (tree / "Makefile").write_text("all:\n\ttrue\n")
    return tree


def test_configure_tree_does_not_crash(tmp_path: Path):
    """The regression: a tree WITH a configure script crashed with
    ``AttributeError: 'bool' object has no attribute 'stat'``."""
    tree = _make_tree(tmp_path, configure=True)
    prepare, build = resolve_c_build(tree, "sqlite-history", "")
    assert build.startswith("make -j"), (prepare, build)


def test_preconfigured_branch(tmp_path: Path):
    """configure present + executable, no configure.ac → ./configure / make."""
    tree = _make_tree(tmp_path, configure=True, executable=True)
    _, build = resolve_c_build(tree, "x-history", "")
    assert build.startswith("make -j")


def test_non_executable_configure_falls_to_unknown(tmp_path: Path):
    """A non-executable configure (mode 0o644) is not a usable pre-configured
    tree — the detection must not crash and must not take the configure path."""
    tree = _make_tree(tmp_path, configure=True, executable=False)
    _, build = resolve_c_build(tree, "x-history", "")
    assert build == "true"  # unknown build system — honest decline


def test_sha_probe_agrees_with_dir_probe(tmp_path: Path):
    """resolve_c_build_at_sha must classify the same tree the dir probe does."""
    tree = _make_tree(tmp_path, configure_ac=True, configure=True)
    subprocess.run(["git", "init", "-q", str(tree)], check=True,
                   capture_output=True)
    subprocess.run(["git", "-C", str(tree), "add", "-A"], check=True,
                   capture_output=True)
    subprocess.run(
        ["git", "-C", str(tree), "commit", "-q", "-m", "t",
         "--author=t <t@t>", "--date=2005-01-01 +0000"],
        check=True, capture_output=True,
        env={"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
             "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
             "PATH": "/usr/bin:/bin:/usr/local/bin", "HOME": str(tmp_path)})
    sha = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True
                         ).stdout.strip()
    dir_pair = resolve_c_build(tree, "sqlite-history", "")
    sha_pair = resolve_c_build_at_sha(tree, sha, "sqlite-history", "")
    assert dir_pair == sha_pair, (dir_pair, sha_pair)
    assert "autoreconf" in sha_pair[0]  # configure.ac wins over pre-configured


def test_ready_makefile_prefers_verified_map(tmp_path: Path, monkeypatch):
    """A ready-Makefile dataset with a C_BUILD_COMMANDS entry uses it
    verbatim EXCEPT the parallelism (the era-verified stack rides
    verbatim; R51-IC4 supersedes the old -j4-verbatim assertion — the
    harness owns jobs, never the host's cpu_count and never the table's
    baked -j4)."""
    tree = _make_tree(tmp_path, makefile=True)
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)  # RR46-19
    _, build = resolve_c_build(tree, "redis-history",
                               C_PREPARE_COMMANDS["redis-history"])
    # the verified FLAGS, at the harness's own serial default
    assert build.startswith("make -j1 ")
    assert "gnu99" in build and "MALLOC=libc" in build


def test_empty_tree_honest_decline(tmp_path: Path):
    tree = _make_tree(tmp_path)
    assert resolve_c_build(tree, "x-history", "") == ("", "true")


def test_autotools_tree_of_a_dataset_with_an_era_build_command(
        tmp_path: Path, monkeypatch):
    """json-c's autotools trees carry -Werror in the CFLAGS their configure
    writes AFTER anything the caller exports, so the gate's generic make
    died on today's gcc warnings. The dataset's era build command takes its
    place, with the flag last. A cmake tree of the same dataset and an
    autotools tree of any other dataset are decided as before."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    tree = _make_tree(tmp_path, configure_ac=True)
    prepare, build = resolve_c_build(tree, "jsonc-history", "")
    assert "autoreconf" in prepare
    assert build.startswith("make -j1 CFLAGS=")
    assert build.index("sed -n") < build.index("-Wno-error")
    for sub in ("other", "cm"):
        (tmp_path / sub).mkdir()
    _, build = resolve_c_build(
        _make_tree(tmp_path / "other", configure_ac=True), "x-history", "")
    assert build == "make -j1"
    _, build = resolve_c_build(
        _make_tree(tmp_path / "cm", cmake=True), "jsonc-history",
        C_PREPARE_COMMANDS["jsonc-history"])
    assert build == "cmake --build build"


def test_libuv_autotools_tree_runs_its_own_bootstrap(
        tmp_path: Path, monkeypatch):
    """libuv's configure.ac includes an m4 file that the tree's autogen.sh
    writes and that the repository never tracked, so autoreconf stops on it.
    The autotools arm runs the tree's script instead, under the flags of the
    entry, and configures and builds as before. On a tree of that shape: the
    script writes the file, the configure step needs it, and the flags the
    entry exports are the ones configure sees."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    for sub in ("libuv", "other"):
        (tmp_path / sub).mkdir()
    tree = _make_tree(tmp_path / "libuv", configure_ac=True)
    (tree / "autogen.sh").write_text(
        "#!/bin/sh\nmkdir -p m4\n"
        "echo built > m4/libuv-extra-automake-flags.m4\n")
    (tree / "configure").write_text(
        "#!/bin/sh\n"
        "test -f m4/libuv-extra-automake-flags.m4 || exit 1\n"
        "echo \"CFLAGS = $CFLAGS\" > Makefile\necho 'all:' >> Makefile\n")
    (tree / "configure").chmod(0o755)
    prepare, build = resolve_c_build(tree, "libuv-history", "")
    assert "sh autogen.sh" in prepare and "autoreconf -fi" not in prepare
    assert build == "make -j1"
    p = subprocess.run(prepare + " && " + build + " && cat Makefile",
                       shell=True, cwd=tree, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    assert ("CFLAGS = -std=gnu99 -fpermissive -D_DEFAULT_SOURCE -D_BSD_SOURCE"
            in p.stdout), p.stdout
    # any other dataset's autotools tree is bootstrapped as before
    other, _ = resolve_c_build(
        _make_tree(tmp_path / "other", configure_ac=True), "x-history", "")
    assert "autoreconf -fi" in other and "autogen" not in other


def test_libuv_s_hand_written_makefile_takes_the_era_flags(
        tmp_path: Path, monkeypatch):
    """The seventeen merges of libuv-history before 2013-07 carry a
    hand-written Makefile and no configure: the arm of a ready Makefile
    builds them with the entry's flags, at one job."""
    monkeypatch.delenv("CAPYBASE_BUILD_JOBS", raising=False)
    tree = _make_tree(tmp_path, makefile=True)
    assert resolve_c_build(tree, "libuv-history", "") == (
        "", "make -j1 CFLAGS='-std=gnu99 -fpermissive'")


def test_the_era_flag_comes_last_and_leaves_the_trees_flags(tmp_path: Path):
    """The command as the harness runs it, through a shell, on a Makefile of
    the shape configure writes for these trees (the tree's flags, then what
    comes after them). A file today's gcc warns on does not build under the
    tree's -Werror alone and builds under the entry, which keeps the tree's
    flags and adds its own last."""
    import shutil
    import pytest
    from corpus._realworld_build import C_AUTOTOOLS_BUILD_COMMANDS
    if not shutil.which("gcc") or not shutil.which("make"):
        pytest.skip("no gcc and make")
    tree = tmp_path / "t"
    tree.mkdir()
    (tree / "a.c").write_text("int f(void) { int unused; return 1; }\n")
    (tree / "Makefile").write_text(
        "CFLAGS = -Wall -Werror -D_GNU_SOURCE\n"
        "all: a.o\na.o: a.c\n\t$(CC) $(CFLAGS) -DNDEBUG -c a.c -o a.o\n")
    plain = subprocess.run("make -j1", shell=True, cwd=tree,
                           capture_output=True, text=True)
    assert "-Werror=unused-variable" in plain.stderr, plain.stderr
    assert plain.returncode != 0 and not (tree / "a.o").exists()
    r = subprocess.run(C_AUTOTOOLS_BUILD_COMMANDS["jsonc-history"],
                       shell=True, cwd=tree, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert (tree / "a.o").exists()
    # the tree's own flags rode along, and the entry's came after them
    assert "-Wall -Werror -D_GNU_SOURCE -Wno-error -DNDEBUG" in r.stdout, r.stdout


# ---------------------------------------------------------------------------
# S30-140: the era-libtool class — trees that commit their own build
# machinery (build/libtool.m4 + build/ltmain.sh, the php-src shape) get
# their OWN bootstrap (./buildconf), never host libtoolize. The generic
# autoreconf -fi mixes host ltmain with era-pinned LT_INIT macros and
# every libtool invocation dies at build time ("libtool: Version
# mismatch error" — the s29 php six, six merge-attributed escalations
# that were environment).
# ---------------------------------------------------------------------------

def _make_tree_with_buildconf(td: Path, *, ltmain: bool = True,
                              executable: bool = True) -> Path:
    tree = _make_tree(td, configure_ac=True)
    bc = tree / "buildconf"
    bc.write_text("#!/bin/sh\n")
    mode = bc.stat().st_mode
    bc.chmod(mode | stat_mod.S_IXUSR if executable else mode & ~0o111)
    if ltmain:
        (tree / "build").mkdir()
        (tree / "build" / "ltmain.sh").write_text("VERSION=1.5.26\n")
    return tree


def test_era_buildconf_class_uses_the_trees_own_bootstrap(tmp_path: Path):
    """The php shape: executable buildconf + committed build/ltmain.sh →
    ./buildconf --force + ./configure with the S30-4b per-part rc
    discipline (both rcs on stderr, configure's rc propagating) — and
    host libtoolize (autoreconf) NEVER runs."""
    tree = _make_tree_with_buildconf(tmp_path)
    prepare, build = resolve_c_build(tree, "php-history", "")
    assert "./buildconf --force" in prepare
    assert "autoreconf" not in prepare
    assert "buildconf_rc=%d configure_rc=%d" in prepare
    assert '(exit "$_cb_cfg")' in prepare  # configure's rc propagates
    assert build.startswith("make -j")


def test_era_buildconf_requires_committed_ltmain(tmp_path: Path):
    """A buildconf WITHOUT committed build/ltmain.sh is not the class —
    the generic autoreconf path runs (the machinery half is the point:
    era-consistent halves need an era-pinned half to keep)."""
    tree = _make_tree_with_buildconf(tmp_path, ltmain=False)
    prepare, _ = resolve_c_build(tree, "x-history", "")
    assert "autoreconf" in prepare
    assert "buildconf" not in prepare


def test_era_buildconf_requires_executable_bit(tmp_path: Path):
    """A non-executable buildconf (mode 0o644) is not a usable bootstrap —
    same rule as the pre-configured branch's configure check."""
    tree = _make_tree_with_buildconf(tmp_path, executable=False)
    prepare, _ = resolve_c_build(tree, "x-history", "")
    assert "autoreconf" in prepare
    assert "buildconf" not in prepare


def test_sha_probe_agrees_on_the_era_buildconf_class(tmp_path: Path):
    """Both probes must classify the php shape identically — the sha
    probe reads the committed build/ltmain.sh through the object store
    (its top-level scan skips subdirectories by design)."""
    import os as _os
    tree = _make_tree_with_buildconf(tmp_path)
    env = {**_os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
           "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    subprocess.run(["git", "init", "-q", "-b", "main", str(tree)],
                   check=True, capture_output=True)
    subprocess.run(["git", "-C", str(tree), "add", "-A"], check=True,
                   capture_output=True)
    subprocess.run(["git", "-C", str(tree), "commit", "-q", "-m", "t"],
                   check=True, capture_output=True, env=env)
    sha = subprocess.run(["git", "-C", str(tree), "rev-parse", "HEAD"],
                         capture_output=True, text=True, check=True
                         ).stdout.strip()
    dir_pair = resolve_c_build(tree, "php-history", "")
    sha_pair = resolve_c_build_at_sha(tree, sha, "php-history", "")
    assert dir_pair == sha_pair, (dir_pair, sha_pair)
    assert "./buildconf --force" in sha_pair[0]


# ---------------------------------------------------------------------------
# S30-146 (tikv-0019's forensic round): the hunk-cut pre-filter. A side's
# entity cut mid-body by the conflict-hunk boundary parses to NOTHING
# (tree-sitter drops the unterminated function), so the model's COMPLETED
# copy of the same function read as hallucinated — the risk engine vetoed
# a validation-passing correct merge on it. The docstring's contract was
# always NAME-level; restored at SIGNATURE precision.
# ---------------------------------------------------------------------------

def test_hunk_cut_side_entity_is_attributed():
    from capybase.adapters import structural
    cur_frag = (
        "    }\n}\n\nimpl Debug for TableEngine {\n"
        "    fn fmt(&self, f: &mut Formatter) -> fmt::Result {\n"
        "        write!(f, \"Table\")\n")  # cut mid-body by the hunk
    rep_frag = ""
    resolved = (
        "impl Debug for TableEngine {\n"
        "    fn fmt(&self, f: &mut Formatter) -> fmt::Result {\n"
        "        write!(f, \"Table\")\n    }\n}\n")
    un = structural.unattributed_entities("", cur_frag, rep_frag,
                                          resolved, "rust")
    assert un == [], [(e.kind, e.name) for e in (un or [])]


def test_genuinely_hallucinated_entity_still_flags():
    from capybase.adapters import structural
    cur_frag = "fn existing(x: i32) -> i32 {\n    x\n}\n"
    halluc = "fn totally_new_helper(x: i32) -> i32 {\n    x + 1\n}\n"
    un = structural.unattributed_entities("", cur_frag, "", halluc, "rust")
    assert [(e.kind, e.name) for e in un] == [("function",
                                               "totally_new_helper")]


def test_redis_era_stack_demotes_pointer_type_promotions():
    """S30-149 (redis-0048): the era CC wrapper must carry the
    incompatible-pointer-types demotion — era gcc warned on long long* vs
    int64_t*(=long*) mismatches, gcc 14+ errors by default, and the
    sprint-26 'era-honest oracle-dead' trio (0040/0047/0048) was this flag
    short of buildable. VERIFIED on the aaada3f tree: rc=0 with it,
    Error 1 without."""
    from corpus._realworld_build import C_BUILD_COMMANDS
    redis = C_BUILD_COMMANDS["redis-history"]
    assert "-Wno-error=incompatible-pointer-types" in redis
    assert "-std=gnu99" in redis and "-fcommon" in redis  # the prior stack stands
