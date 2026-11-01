

def test_rr20_08_linked_worktree_still_sees_admin_entries(tmp_path):
    """RR20-08 (fails pre-fix: the fabricated admin entry is INVISIBLE
    — repo/.git is a FILE in a linked worktree, so repo/.git/worktrees
    never existed and Signal 2 scanned nothing): cleanup invoked from
    inside a linked worktree must resolve the COMMON git dir for both
    the admin scan and the main-worktree identity."""
    import subprocess
    from pathlib import Path
    from capybase.cleanup import _owned_worktrees
    from capybase.git_backend import GitBackend

    main = tmp_path / "main"
    main.mkdir()
    def g(*a):
        subprocess.run(["git", "-C", str(main), *a], check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    (main / "f.txt").write_text("x\n")
    g("add", "-A"); g("-c", "user.email=t@t", "-c", "user.name=t",
                      "commit", "-q", "-m", "base")
    linked = tmp_path / "linked"
    g("worktree", "add", "-q", str(linked), "-b", "wt-branch")

    # a crash-shaped admin leftover in the MAIN repo's admin dir:
    # capybase- prefix (s27-86: + tempdir residence ⇒ owned)
    import tempfile
    stale = Path(tempfile.gettempdir()) / "capybase-rr20-08-stale-wt"
    stale.mkdir(exist_ok=True)
    admin = main / ".git" / "worktrees" / "capybase-candidate-rr2008"
    admin.mkdir(parents=True)
    (admin / "gitdir").write_text(f"{stale}/.git\n", encoding="utf-8")

    # from the LINKED worktree root (its .git is a FILE)
    assert (linked / ".git").is_file()
    owned = _owned_worktrees(GitBackend(main), linked)
    assert str(stale) in owned                    # pre-fix: missing
    # the invoking worktree keeps main's immunity (never remove cwd)
    assert str(linked) not in owned
    assert str(main) not in owned
    # and the main-root invocation still behaves identically
    owned_main = _owned_worktrees(GitBackend(main), main)
    assert str(stale) in owned_main
    assert str(linked) not in owned_main   # wt-branch is not a capybase branch
