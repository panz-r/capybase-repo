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
    stdin=DEVNULL (stash-verifiable leg of the contract pin)."""
    import inspect
    from capybase.git_backend import GitBackend
    src = inspect.getsource(GitBackend._run_raw)
    assert 'setdefault("LC_ALL", "C")' in src
    assert '"GIT_PAGER"] = "cat"' in src
    assert '"PAGER"] = "cat"' in src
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
