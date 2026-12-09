from capybase.git_backend import GitBackend


def test_clean_worktree(git_backend, repo):
    assert git_backend.worktree_is_clean()


def test_unmerged_paths(conflicted_repo):
    git = GitBackend(conflicted_repo["repo"])
    unmerged = git.list_unmerged_paths()
    assert len(unmerged) == 1
    entry = unmerged[0]
    assert entry.path == "app.py"
    assert entry.mode == "UU"
    # all three stages present
    assert {1, 2, 3} <= set(entry.stages)


def test_read_stage_blobs(conflicted_repo):
    git = GitBackend(conflicted_repo["repo"])
    assert git.read_stage_blob("app.py", 1).decode() == conflicted_repo["base"]
    assert git.read_stage_blob("app.py", 2).decode() == conflicted_repo["current"]
    assert git.read_stage_blob("app.py", 3).decode() == conflicted_repo["replayed"]


def test_rebase_in_progress(conflicted_repo):
    git = GitBackend(conflicted_repo["repo"])
    assert git.rebase_in_progress()


def test_worktree_file_has_markers(conflicted_repo):
    git = GitBackend(conflicted_repo["repo"])
    text = git.read_worktree_file("app.py").decode()
    assert "<<<<<<<" in text and "=======" in text and ">>>>>>>" in text


def test_rebase_progress_mid_rebase(conflicted_repo):
    """(msgnum, end) while a rebase is stopped — the dropped-empty-pick
    signal. A pick resolved to no-change gets DROPPED: HEAD does not move,
    but the rebase's position does (cython-0020: four CI picks dropped one
    per iteration; the head-only stuck-guard killed the healthy rebase)."""
    git = GitBackend(conflicted_repo["repo"])
    prog = git.rebase_progress()
    assert prog is not None
    # Exact: the fixture replays exactly one commit — a swapped tuple
    # must not pass (msgnum >= 1 and end >= msgnum are swap-blind).
    assert prog == (1, 1)


def test_rebase_progress_none_when_clean(repo):
    git = GitBackend(repo)
    assert git.rebase_progress() is None


def test_unmerged_paths_dedupes_stages(conflicted_repo):
    git = GitBackend(conflicted_repo["repo"])
    assert git.unmerged_paths() == ["app.py"]


def test_rr15_22_run_raw_sanitized(tmp_path, monkeypatch):
    """RR15-22: _run_raw ran git WITHOUT _run's sanitization — no
    LC_ALL, no pager overrides, inherited stdin — so a pager or
    credential helper in the environment could block mid-blob-read
    and localized messages could leak into parsed output. The same
    env (C locale, GIT_PAGER/PAGER=cat) and stdin=DEVNULL apply."""
    import os
    import subprocess
    from capybase.git_backend import GitBackend
    repo = tmp_path / "r"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo,
                   check=True, capture_output=True)
    (repo / "f.txt").write_text("hello\n")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True,
                   capture_output=True)
    subprocess.run(["git", "-c", "user.email=a@b", "-c", "user.name=a",
                    "commit", "-qm", "x"], cwd=repo, check=True,
                   capture_output=True)
    # a hostile environment: a pager that would block on stdin
    monkeypatch.setenv("GIT_PAGER", "cat > /dev/null; read line")
    monkeypatch.setenv("PAGER", "less")
    monkeypatch.setenv("LC_ALL", "fr_FR.UTF-8")
    gb = GitBackend(repo)
    assert gb._run_raw(["cat-file", "blob", "HEAD:f.txt"]) == b"hello\n"
    # the config-derived commands stay parseable under the C locale
    assert b"main" in gb._run_raw(["branch", "--show-current"])


def test_rr15_22_run_raw_sanitization_wired():
    """The wiring freeze for RR15-22: _run_raw must carry _run's
    sanitization — LC_ALL default, both pager overrides, and
    stdin=DEVNULL (stash-verifiable leg of the contract pin).
    MOVED-LAW (RF-752/RR38-13): the locale/pager pins moved into
    session_git_env (shared by _run and _run_raw so they cannot
    drift); the freeze asserts the helper's pins PLUS _run_raw's
    adoption of it."""
    import inspect
    from capybase.git_backend import GitBackend, session_git_env
    src = inspect.getsource(GitBackend._run_raw)
    assert "session_git_env()" in src
    helper = inspect.getsource(session_git_env)
    assert 'setdefault("LC_ALL", "C")' in helper
    assert '"GIT_PAGER"] = "cat"' in helper
    assert '"PAGER"] = "cat"' in helper
    assert "stdin=subprocess.DEVNULL" in src


def test_rr20_12_backup_namespace_matching_is_component_bound(tmp_path):
    """RR20-12 DISPOSITIONED OBSERVATION-FALSE (freeze pin): the report
    claims for-each-ref's bare pattern (no trailing slash) matches
    STRING prefixes, so capybase/backup_test and capybase/backups-archive
    would be listed (and pruned!). Live-probed on git 2.53: the pattern
    matches 'completely or from the beginning up to a slash' (component
    boundary, git-for-each-ref's documented rule) — the sibling-prefix
    branches are NOT listed, bare and slash forms identical. This pin
    freezes that boundary so a regression (or a git behavior change)
    can't silently admit user branches to backup pruning."""
    import subprocess
    from capybase.git_backend import GitBackend

    repo = tmp_path / "ns"
    repo.mkdir()

    def g(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (repo / "f").write_text("x\n")
    g("add", "-A"); g("commit", "-q", "-m", "base")
    g("branch", "capybase/backup/main@20260101-000000")
    g("branch", "capybase/backup_test")
    g("branch", "capybase/backups-archive")
    gb = GitBackend(repo)
    assert gb.list_backup_refs() == \
        ["capybase/backup/main@20260101-000000"]


def test_rr20_37_empty_tree_oid_matches_repo_format(tmp_path):
    """RR20-37 (live-probed: the SHA-1 literal is 'unknown revision'
    in a --object-format=sha256 repo — root-commit diffs aborted):
    the empty-tree oid is computed per repo format (hash-object of
    empty stdin), matching the SHA-1 constant on sha1 repos and
    git's own value on sha256; the diff against it works in both."""
    import subprocess
    from capybase.git_backend import GitBackend

    for fmt, want in (
            ("sha1", "4b825dc642cb6eb9a060e54bf8d69288fbee4904"),
            # git's canonical sha256 empty tree — NOTE the report's
            # own constant (6ef8700683...) is WRONG; the live value is
            # 6ef19b41..., which is exactly why the fix computes it
            # per repo instead of trusting a table.
            ("sha256",
             "6ef19b41225c5369f1c104d45d8d85efa9b057b5"
             "3b14b4b9b939dd74decc5321")):
        repo = tmp_path / fmt
        repo.mkdir()
        subprocess.run(
            ["git", "init", "-q", "-b", "main",
             "--object-format", fmt, str(repo)],
            check=True, capture_output=True)
        gb = GitBackend(repo)
        assert gb.empty_tree_oid() == want, fmt
        # cached (same value twice)
        assert gb.empty_tree_oid() == want
        # and the sha256 repo's root commit diffs against it
        if fmt == "sha256":
            subprocess.run(
                ["git", "-C", str(repo), "config", "user.email", "t@t"],
                check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "config", "user.name", "t"],
                check=True, capture_output=True)
            (repo / "f").write_text("x\n")
            subprocess.run(["git", "-C", str(repo), "add", "-A"],
                           check=True, capture_output=True)
            subprocess.run(
                ["git", "-C", str(repo), "-c", "user.email=t@t",
                 "-c", "user.name=t", "commit", "-q", "-m", "root"],
                check=True, capture_output=True)
            head = gb._run_ok(["rev-parse", "HEAD"], what="head")
            out = gb._run_ok(
                ["diff", "--name-status", "-M", want, head.strip()],
                what="root diff")
            assert out.strip().startswith("A\tf")


def test_rr21_49_blob_at_preserves_binary_bytes(tmp_path):
    """RR21-49 (fails pre-fix): blob_at ran the TEXT runner — stdout
    decoded as UTF-8 with errors='replace' and re-encoded, mapping
    every invalid byte to the 3-byte replacement sequence (probe
    pre-fix on a real repo: b'\\xff\\xfe\\x00...\\x80' came back as
    b'\\xef\\xbf\\xbd\\xef\\xbf\\xbd\\x00...\\xef\\xbf\\xbd') — binary
    blobs and non-UTF-8 legacy files irreversibly mangled, their
    digests diverging from git's object database. The RAW runner
    preserves bytes end-to-end; a missing path still reads as None
    (the resurrection scan's deleted-signal)."""
    import subprocess as sp
    repo = tmp_path / "r"
    repo.mkdir()
    def g(*a):
        r = sp.run(["git", "-C", str(repo), *a],
                   capture_output=True, text=True)
        assert r.returncode == 0, (a, r.stderr)
        return r
    g("init", "-q", "-b", "main")
    payload = b"text\xff\xfe\x00binary\x80data"
    (repo / "bin.dat").write_bytes(payload)
    (repo / "t.txt").write_text("plain\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c1")
    git = GitBackend(repo)
    assert git.blob_at("HEAD", "bin.dat") == payload
    assert git.blob_at("HEAD", "t.txt") == b"plain\n"
    assert git.blob_at("HEAD", "nope.bin") is None


def test_path_listings_preserve_non_ascii_and_leading_space(tmp_path):
    """dirty_tracked_files, unmerged_paths, untracked_files, and
    Orchestrator._tracked_files_index use -z + surrogateescape so
    non-ASCII and leading-space paths are never C-quoted or stripped."""
    import subprocess as sp
    from capybase.continue_stash import stash_dirty_for_continue
    from capybase.orchestrator import Orchestrator

    repo = tmp_path / "r"
    repo.mkdir()

    def g(*a, ok=True):
        r = sp.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
        if ok:
            assert r.returncode == 0, (a, r.stderr)
        return r

    g("init", "-q", "-b", "main")
    g("config", "core.quotePath", "true")
    (repo / "café.txt").write_text("base\n", encoding="utf-8")
    (repo / " lead.txt").write_text("base\n", encoding="utf-8")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")

    # Branch conflict on café.txt
    g("checkout", "-qb", "side")
    (repo / "café.txt").write_text("side\n", encoding="utf-8")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "side")

    g("checkout", "-q", "main")
    (repo / "café.txt").write_text("main\n", encoding="utf-8")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "main")

    # Dirty tracked leading-space file and untracked non-ASCII/leading-space files
    (repo / " lead.txt").write_text("dirty\n", encoding="utf-8")
    (repo / "untr café.txt").write_text("u\n", encoding="utf-8")
    (repo / " untr.txt").write_text("u2\n", encoding="utf-8")

    git = GitBackend(repo)
    assert git.dirty_tracked_files() == [" lead.txt"]
    assert sorted(git.untracked_files()) == [" untr.txt", "untr café.txt"]

    orch = Orchestrator.__new__(Orchestrator)
    orch.git = git
    assert orch._tracked_files_index() == {"café.txt", " lead.txt"}

    # Stash dirty tracked café.txt cleanly (previously quoted pathspec failed)
    (repo / " lead.txt").write_text("base\n", encoding="utf-8")
    (repo / "café.txt").write_text("dirty cafe\n", encoding="utf-8")
    assert git.dirty_tracked_files() == ["café.txt"]
    stashed = stash_dirty_for_continue(
        git, ["café.txt"], lambda *a, **k: None, 1, "stash")
    assert stashed is not None
    assert git.dirty_tracked_files() == []

    # Merge conflict on café.txt -> unmerged_paths returns unquoted path
    g("merge", "side", ok=False)
    assert git.unmerged_paths() == ["café.txt"]


def test_write_worktree_file_preserves_executable_mode_on_absent_unmerged(tmp_path):
    """Recreating an absent unmerged executable (e.g. modify/delete conflict
    where the deleting side unlinked the file) must keep mode 100755."""
    import subprocess as sp

    repo = tmp_path / "r"
    repo.mkdir()

    def g(*a, ok=True):
        r = sp.run(["git", "-C", str(repo), *a], capture_output=True, text=True)
        if ok:
            assert r.returncode == 0, (a, r.stderr)
        return r

    g("init", "-q", "-b", "main")
    script = repo / "run.sh"
    script.write_text("#!/bin/sh\necho base\n", encoding="utf-8")
    script.chmod(0o755)
    g("add", "run.sh")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "base")

    g("checkout", "-qb", "side")
    script.write_text("#!/bin/sh\necho side\n", encoding="utf-8")
    g("add", "run.sh")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "side")

    g("checkout", "-q", "main")
    g("rm", "-q", "run.sh")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "delete")

    # Modify/delete conflict: main deleted run.sh, side modified it (100755)
    g("merge", "side", ok=False)
    if script.exists():
        script.unlink()  # simulate absent worktree file
    git = GitBackend(repo)
    unmerged = git.list_unmerged_paths()
    assert len(unmerged) == 1 and unmerged[0].stage_modes.get(3) == "100755"

    git.write_worktree_file("run.sh", b"#!/bin/sh\necho kept\n")
    assert script.stat().st_mode & 0o111
    git.stage_paths(["run.sh"])
    summary = g("diff", "--cached", "--summary").stdout
    assert "mode change 100755 => 100644" not in summary
    assert "create mode 100755 run.sh" in summary




def test_read_blob_wall_timeout_returns_none_not_a_raise(
        tmp_path, monkeypatch):
    """The tree reader is the one blob reader whose wall timeout
    escaped RAW: bare subprocess.run(timeout=...) raises
    TimeoutExpired straight into callers with no blanket (the
    patch-map tree seats), while every sibling reader converts —
    _run_raw raises GitError, check_apply returns the tri-state None.
    A stalled cat-file (an NFS alternates hang, the lazy-fetch class)
    must read as this reader's own failure vocabulary — None, the
    "absent or unreadable" answer whose absent/failed distinction
    blob_in_tree owns — never a raise. A stand-in `git` that sleeps
    makes the wall fire for real."""
    import os
    import time
    shim = tmp_path / "shim"
    shim.mkdir()
    stand_in = shim / "git"
    stand_in.write_text("#!/bin/sh\nexec sleep 30\n")
    stand_in.chmod(0o755)
    repo = tmp_path / "r"
    repo.mkdir()
    monkeypatch.setenv("PATH", f"{shim}:{os.environ['PATH']}")
    from capybase.git_backend import GitBackend
    gb = GitBackend(str(repo), check_git=False, timeout_seconds=1)
    t0 = time.monotonic()
    out = gb.read_blob("0" * 40, "any.txt")
    elapsed = time.monotonic() - t0
    assert out is None                     # the failed read, not a raise
    assert elapsed < 15, elapsed           # within the wall's ballpark
