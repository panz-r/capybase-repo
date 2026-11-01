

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


def test_rr20_18_linked_worktree_alternates_resolve(tmp_path):
    """RR20-18 DISPOSITIONED OBSERVATION-FALSE (freeze pin): the report
    claims `rev-parse --git-path objects` returns a relative
    '.git/objects' that resolves INSIDE the linked worktree's .git FILE.
    Live-probed on git 2.53: --git-path resolves 'objects' as a
    COMMON-DIR path and returns the ABSOLUTE main-repo objects dir
    (<main>/.git/objects), and pathlib's join with an absolute string
    replaces the base — the alternates line is the real, existing
    objects store either way. The blueprint's --git-common-dir leg is a
    no-op arriving at the same path. This pin freezes that the
    alternates written FROM a linked worktree name an existing dir."""
    import shutil
    import subprocess
    from pathlib import Path
    from capybase.candidate_ref import (
        ANCHORS_NAMESPACE, _create_session_odb, _delete_anchors)
    from capybase.git_backend import GitBackend

    main = tmp_path / "main"
    main.mkdir()

    def g(*a):
        subprocess.run(["git", "-C", str(main), *a], check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (main / "f").write_text("x\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t",
      "commit", "-q", "-m", "base")
    head = subprocess.run(["git", "-C", str(main), "rev-parse", "HEAD"],
                          capture_output=True, text=True,
                          check=True).stdout.strip()
    linked = tmp_path / "linked"
    g("worktree", "add", "-q", str(linked), "-b", "wt")
    assert (linked / ".git").is_file()          # the premise's shape

    git = GitBackend(linked)
    scratch_git, scratch = _create_session_odb(
        git, "rr20-18-pin", head, head)
    try:
        alt = scratch / ".git" / "objects" / "info" / "alternates"
        line = alt.read_text(encoding="utf-8").strip()
        # the alternate is the MAIN repo's objects dir and it exists
        assert line.endswith("/objects")
        assert Path(line).is_dir()
        assert line.startswith(str(main))
        # and the scratch can actually read the anchored commit
        out = scratch_git._run_ok(["cat-file", "-t", head],
                                  what="verify alternate")
        assert out.strip() == "commit"
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
        _delete_anchors(GitBackend(main), "rr20-18-pin")
