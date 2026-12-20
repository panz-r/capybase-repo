"""Tests for silent-resurrection detection (:mod:`capybase.resurrection`).

The dangerous case: upstream deliberately deletes dead code (a cleanup commit),
and a replayed branch that predates the cleanup keeps it. Git's 3-way merge can
resolve CLEANLY (no conflict) while resurrecting the dead code — git sees no
conflict, so capybase historically saw none either, and the cleanup was silently
undone. These tests build that exact scenario in a real repo and prove the scan
catches it (and reports nothing when the deletion correctly held).
"""

from __future__ import annotations

from pathlib import Path

from capybase.git_backend import GitBackend
from capybase.resurrection import scan_resurrections

from tests.conftest import git


# ---------------------------------------------------------------------------
# A builder for the silent-resurrection scenario.
# ---------------------------------------------------------------------------


def _build_resurrection_repo(repo: Path) -> dict:
    """A repo with three trees expressing a silent resurrection.

    The scan takes three revisions — base (merge-base), onto (the upstream side
    that deleted content), and result (the merge result). This builder constructs
    them directly so the test exercises the *scan logic* robustly, independent of
    whether a particular git rebase happens to auto-resolve cleanly (git's diff3
    heuristics are inconsistent about resurrecting vs. flagging, which is exactly
    why a dedicated scan is needed):

      base   : app.py with a dead() function (the content onto will delete)
      onto   : deletes dead() (the cleanup commit) — the deletion intent
      result : a commit (off base) that keeps dead() — stands in for whatever
               produced the resurrection (a clean merge, a checkout-recovery, or
               capybase's own resolution that re-added it)

    Returns oids + the repo for the scan assertions.
    """
    base = (
        "def useful():\n    return 1\n\n"
        "def dead():\n    # old impl\n    do_thing()\n    cleanup()\n\n"
    )
    (repo / "app.py").write_text(base)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "base: add useful + dead")
    base_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    # onto (main): the cleanup — deletes dead().
    git(repo, "branch", "feat")  # keep base reachable via feat for the merge-base
    (repo / "app.py").write_text("def useful():\n    return 1\n\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "main: remove dead() cleanup")
    onto_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    # result: off base, keeps dead() + a replay edit — the resurrected tree.
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text(base + "# added by replay\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "result: keeps dead() + replay edit")
    result_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    return {
        "repo": repo,
        "base_oid": base_oid,
        "onto_oid": onto_oid,
        "result_oid": result_oid,
    }


# ---------------------------------------------------------------------------
# scan_resurrections
# ---------------------------------------------------------------------------


def test_scan_declines_a_path_too_large_to_diff():
    """php-history-0042: the end-of-rebase scan walks every path changed
    since the merge base and diffs each with the histogram seam, whose
    memory is the cross-product of matching line positions. A generated
    file of repeated lines (ext/fileinfo/data_file.c: 438K lines, 144
    billion candidate pairs) killed the session at 7 GB after the rebase
    had committed. Past the seam's shared line count the path is
    declined and named through on_oversized; the ordinary file beside it
    is still scanned."""
    import tempfile
    from capybase import resurrection as _rz

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        ctx = _build_resurrection_repo(rp)
        g = GitBackend(rp)
        # A second file in every tree: huge and repetitive. onto drops its
        # last row; the result keeps it whole — a resurrection the seam
        # would find if it could diff the file at all. Built on the
        # builder's own history so app.py's dead() is deleted on onto.
        big = ("\t{0, 0, 0, 0, 0, 0, 0},\n" * (_rz._SCAN_MAX_LINES + 5))
        row = "\t{0, 0, 0, 0, 0, 0, 0},\n"
        g_ = lambda rev: git(rp, "rev-parse", rev).stdout.strip()
        git(rp, "checkout", "-q", ctx["base_oid"])
        (rp / "data.c").write_text(big)
        git(rp, "add", "data.c")
        git(rp, "commit", "-q", "-m", "base: adds the generated table")
        base_oid = g_("HEAD")
        git(rp, "checkout", "-q", ctx["onto_oid"])
        (rp / "data.c").write_text(big[:-len(row)])
        git(rp, "add", "data.c")
        git(rp, "commit", "-q", "-m", "onto: drops the table's last row")
        onto_oid = g_("HEAD")
        git(rp, "checkout", "-q", "-b", "res", base_oid)
        (rp / "app.py").write_text(
            (rp / "app.py").read_text() + "\n# replay\n")
        git(rp, "commit", "-q", "-am", "result: the table kept whole")
        result_oid = g_("HEAD")

        seen: list[str] = []
        findings = scan_resurrections(
            g, base_oid=base_oid, onto_oid=onto_oid,
            result_oid=result_oid, on_oversized=seen.append)
        assert seen == ["data.c"]
        assert [f.path for f in findings] == ["app.py"]  # the scan still ran
        # without the callback the decline is silent, never a raise; the
        # ordinary file's finding is unchanged
        assert [f.path for f in scan_resurrections(
            g, base_oid=base_oid, onto_oid=onto_oid,
            result_oid=result_oid)] == ["app.py"]
        assert seen == ["data.c"]  # one report per scan that reaches it


def test_scan_detects_silent_resurrection():
    """The headline case: the merge result resurrects deliberately-deleted dead()."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        ctx = _build_resurrection_repo(rp)
        g = GitBackend(rp)
        findings = scan_resurrections(
            g,
            base_oid=ctx["base_oid"],
            onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"],
        )
        assert len(findings) == 1
        f = findings[0]
        assert f.path == "app.py"
        # The dead() block came back whole.
        assert any("dead()" in b.text and "do_thing()" in b.text for b in f.blocks)
        assert f.resurrected_line_count >= 3
        # The deleting commit's subject is attributed (the cleanup).
        assert "remove dead()" in f.deleting_commit


def test_scan_reports_nothing_when_deletion_held():
    """When the deletion correctly held in the result, nothing is flagged."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        ctx = _build_resurrection_repo(rp)
        g = GitBackend(rp)
        # Use main's tree (the deletion held) as the result — no resurrection.
        findings = scan_resurrections(
            g,
            base_oid=ctx["base_oid"],
            onto_oid=ctx["onto_oid"],
            result_oid=ctx["onto_oid"],
        )
        assert findings == []


def test_scan_reports_nothing_when_onto_deleted_nothing():
    """If onto didn't delete anything, there's nothing to resurrect."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        (rp / "a.txt").write_text("a\n")
        git(rp, "add", "-A")
        git(rp, "commit", "-q", "-m", "base")
        base_oid = git(rp, "rev-parse", "HEAD").stdout.strip()

        git(rp, "branch", "feat")
        git(rp, "checkout", "-q", "feat")
        (rp / "b.txt").write_text("b\n")
        git(rp, "add", "-A")
        git(rp, "commit", "-q", "-m", "feat: add b")

        git(rp, "checkout", "-q", "main")
        (rp / "c.txt").write_text("c\n")
        git(rp, "add", "-A")
        git(rp, "commit", "-q", "-m", "main: add c")
        main_oid = git(rp, "rev-parse", "HEAD").stdout.strip()

        g = GitBackend(rp)
        assert scan_resurrections(
            g, base_oid=base_oid, onto_oid=main_oid, result_oid=main_oid
        ) == []


def test_scan_never_raises_on_missing_revs(repo: Path):
    """Advisory detection must not raise on bogus revisions."""
    g = GitBackend(repo)
    assert scan_resurrections(
        g, base_oid="nope", onto_oid="also-nope", result_oid="bad"
    ) == []


# ---------------------------------------------------------------------------
# classify_deletion_stability (pure function)
# ---------------------------------------------------------------------------

from capybase.merge_intent import classify_deletion_stability


def test_stability_stable_deletion():
    """Block present in early blobs, absent in all later blobs → stable."""
    block = ["int dead_func(void) {", "    return 42;", "}"]
    seq = [
        "int dead_func(void) {\n    return 42;\n}\nint live(void) { return 0; }",
        "int live(void) { return 0; }",  # deleted here
        "int live(void) { return 0; }",  # still gone
        "int live(void) { return 0; }",  # tip: still gone
    ]
    assert classify_deletion_stability(block, seq) == "stable"


def test_stability_transient_deletion():
    """Block deleted then re-added on the same branch → transient."""
    block = ["int dead_func(void) {", "    return 42;", "}"]
    seq = [
        "int dead_func(void) {\n    return 42;\n}\nint live(void) { return 0; }",
        "int live(void) { return 0; }",  # deleted
        "int dead_func(void) {\n    return 42;\n}\nint live(void) { return 0; }",  # re-added!
        "int dead_func(void) {\n    return 42;\n}\nint live(void) { return 0; }",  # tip: present
    ]
    assert classify_deletion_stability(block, seq) == "transient"


def test_stability_absent():
    """Block never present in the sequence → absent."""
    block = ["int dead_func(void) {", "    return 42;", "}"]
    seq = ["int live(void) { return 0; }"]
    assert classify_deletion_stability(block, seq) == "absent"


def test_stability_empty_sequence():
    assert classify_deletion_stability(["line"], []) == "absent"


# ---------------------------------------------------------------------------
# History-walk stability filtering in scan_resurrections
# ---------------------------------------------------------------------------


def _build_transient_repo(repo: Path) -> dict:
    """A repo where the deletion was transient (deleted, re-added, then deleted again).

    This creates a scenario where the 3-way check WOULD flag a resurrection
    (base has dead(), onto tip doesn't, result has it), but the history walk
    reveals the deletion was NOT stable: dead() was briefly re-added between the
    two deletions, proving the removal was not a deliberate permanent cleanup.

    base  : app.py with dead() present.
    onto  : DELETE dead() → RE-ADD dead() → DELETE dead() again. At the onto
            tip, dead() is absent. The 3-way check sees a deletion. But the
            history walk shows dead() was re-added mid-history → transient.
    result: a commit off base that keeps dead() — the merge result.
    """
    base = (
        "def useful():\n    return 1\n\n"
        "def dead():\n    do_thing()\n    cleanup()\n\n"
    )
    (repo / "app.py").write_text(base)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "base: add useful + dead")
    base_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    git(repo, "branch", "feat")
    # Delete dead().
    (repo / "app.py").write_text("def useful():\n    return 1\n\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "onto: remove dead() (first removal)")
    # Re-add dead() (the transient re-introduction).
    (repo / "app.py").write_text(base)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "onto: re-add dead() (transient)")
    # Delete dead() again (so the tip doesn't have it — 3-way flags it).
    (repo / "app.py").write_text("def useful():\n    return 1\n\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "onto: remove dead() again")
    onto_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    # result: off base, keeps dead().
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text(base + "# replay edit\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "result: keeps dead()")
    result_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    return {
        "repo": repo, "base_oid": base_oid,
        "onto_oid": onto_oid, "result_oid": result_oid,
    }


def test_scan_filters_transient_deletion():
    """A transient deletion (deleted, re-added, then deleted again on the same
    branch) should NOT be flagged as a resurrection — the stability walk
    recognizes the content was re-introduced, proving the removal was not a
    deliberate permanent cleanup."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        ctx = _build_transient_repo(rp)
        g = GitBackend(rp)
        # With history_depth > 0, the transient deletion is filtered out.
        findings = scan_resurrections(
            g,
            base_oid=ctx["base_oid"],
            onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"],
            history_depth=50,
        )
        assert findings == [], (
            f"transient deletion should be filtered; got {len(findings)} findings"
        )


def test_scan_without_history_walk_still_flags_transient():
    """When history_depth=0 (disabled), the old 3-way behavior is preserved —
    the transient deletion IS flagged (no stability filter applied)."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        ctx = _build_transient_repo(rp)
        g = GitBackend(rp)
        findings = scan_resurrections(
            g,
            base_oid=ctx["base_oid"],
            onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"],
            history_depth=0,
        )
        # Without the stability filter, the 3-way check flags it.
        assert len(findings) >= 1, "3-way check should flag without stability filter"


def test_scan_without_history_records_unknown_not_stable():
    """(fails pre-fix): with the history walk skipped (depth 0) — or
    failed, its error swallowed into no sequence — every candidate took
    the default 'stable' and the journal recorded 'stability: stable':
    a verification that never ran, which a bundle reader takes for a
    verified-stable deletion. The conservative alarm keeps its
    direction (the flag fires on both values); the label records what
    actually ran."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        ctx = _build_resurrection_repo(rp)
        g = GitBackend(rp)
        findings = scan_resurrections(
            g,
            base_oid=ctx["base_oid"],
            onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"],
            history_depth=0,
        )
        assert len(findings) >= 1
        labels = [b.extra.get("stability")
                  for f in findings for b in f.blocks]
        assert labels and all(v == "unknown" for v in labels), labels


def test_scan_stable_deletion_still_flagged_with_history():
    """A stable deletion (deleted and never re-added) is still flagged even with
    the history walk enabled."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        ctx = _build_resurrection_repo(rp)
        g = GitBackend(rp)
        findings = scan_resurrections(
            g,
            base_oid=ctx["base_oid"],
            onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"],
            history_depth=50,
        )
        assert len(findings) == 1
        f = findings[0]
        # The block should carry stability info.
        assert any(b.extra.get("stability") == "stable" for b in f.blocks)


def test_scan_finds_resurrection_with_replayed_oid_unchanged():
    """Regression: when ``replayed_oid`` is passed AND the replayed branch
    merely carried the deleted content forward unchanged from base, the
    convergent-add filter must NOT suppress the finding.

    The orchestrator always passes ``replayed_oid``. A resurrection's block
    came from base, so it also appears verbatim in any side that didn't edit
    it. An earlier version of the convergent-add filter compared the block
    against the other side's FULL blob — which matched (the replayed side
    still had ``dead()`` because it never removed it) and wrongly classified
    every genuine resurrection as a "convergent addition". The fix compares
    against lines the other side ADDED relative to base, not its full blob.
    """
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        ctx = _build_resurrection_repo(rp)
        g = GitBackend(rp)
        # replayed_oid == base_oid: the replayed branch never touched the file,
        # so its blob is identical to base (dead() present, carried forward).
        findings = scan_resurrections(
            g,
            base_oid=ctx["base_oid"],
            onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"],
            replayed_oid=ctx["base_oid"],
            history_depth=50,
        )
        assert len(findings) == 1, (
            "resurrection must be flagged even when the replayed side carried "
            f"the content forward unchanged; got {len(findings)}"
        )
        assert findings[0].path == "app.py"


def test_scan_filters_genuine_convergent_addition():
    """When both sides INDEPENDENTLY ADD the same new block (relative to base),
    the result legitimately includes it — that's a convergent addition, not a
    resurrection, and must NOT be flagged. This is the case the convergent-add
    filter exists to suppress (and must keep suppressing after the fix that
    scoped it to added-lines only)."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        base = "def useful():\n    return 1\n\n"
        (rp / "app.py").write_text(base)
        git(rp, "add", "app.py")
        git(rp, "commit", "-q", "-m", "base")
        base_oid = git(rp, "rev-parse", "HEAD").stdout.strip()

        new_block = (
            "def shared_new():\n    alpha()\n    beta()\n    gamma()\n\n"
        )
        # onto: ADDS shared_new()
        git(rp, "branch", "feat")
        (rp / "app.py").write_text(base + new_block)
        git(rp, "add", "app.py")
        git(rp, "commit", "-q", "-m", "main: add shared_new")
        onto_oid = git(rp, "rev-parse", "HEAD").stdout.strip()
        # replayed: ALSO adds shared_new() (independently)
        git(rp, "checkout", "-q", "feat")
        (rp / "app.py").write_text(base + new_block)
        git(rp, "add", "app.py")
        git(rp, "commit", "-q", "-m", "result: also adds shared_new")
        result_oid = git(rp, "rev-parse", "HEAD").stdout.strip()

        g = GitBackend(rp)
        findings = scan_resurrections(
            g,
            base_oid=base_oid,
            onto_oid=onto_oid,
            result_oid=result_oid,
            replayed_oid=base_oid,
            min_block_lines=3,
            history_depth=50,
        )
        assert findings == [], (
            "convergent addition (both sides added the same new block) must "
            f"not be flagged; got {len(findings)}"
        )



def test_rr16_47_attribution_names_the_deleter_not_the_last_toucher(
        tmp_path):
    """RR16-47: _deleting_commit_subject took the LAST commit touching
    the path — this detector's dominant class is INTRA-FILE block
    deletions (the file lives on), so any later cosmetic edit to the
    same file hijacked the audit attribution (probe pre-fix: 'B: fix
    typo' named as the deleter of A's dead-helper cleanup, sending
    resurrection triage to the wrong commit). The attribution is
    needle-pickaxed now: -S<first deleted line> names the commit that
    changed that line's count; --diff-filter=D confirms whole-file
    deletions; the bare last-touch stays the final fallback (the
    blueprint's filter ALONE would have emptied the attribution for
    every intra-file finding — the common case)."""
    import subprocess
    from pathlib import Path
    from capybase.git_backend import GitBackend
    from capybase.resurrection import _deleting_commit_subject

    repo = tmp_path / "r"
    repo.mkdir()
    def git(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True, text=True)
    git("init", "-q", "-b", "main")
    (repo / "utils.py").write_text(
        "def keep():\n    return 1\n\ndef old_helper():\n"
        "    return 42\n    return 43\n    return 44\n")
    git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t",
                          "commit", "-qm", "base")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    (repo / "utils.py").write_text("def keep():\n    return 1\n")
    git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t",
                          "commit", "-qm", "A: remove dead helper")
    (repo / "utils.py").write_text(
        "# tidy\n\ndef keep():\n    return 1\n")
    git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t",
                          "commit", "-qm", "B: fix typo")
    onto = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    gb = GitBackend(repo)
    # the victim: with the needle, A is named despite B touching last
    assert _deleting_commit_subject(
        gb, base, onto, "utils.py",
        needle="def old_helper():") == "A: remove dead helper"
    # whole-file deletion leg: the D filter names it
    (repo / "extra.py").write_text("x = 1\n")
    git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t",
                          "commit", "-qm", "C: add extra")
    base2 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                           capture_output=True, text=True).stdout.strip()
    git("rm", "-q", "extra.py")
    git("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm",
        "D: drop extra")
    (repo / "utils.py").write_text("# tidy2\n\ndef keep():\n    return 1\n")
    git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t",
                          "commit", "-qm", "E: touch other file")
    onto2 = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                           capture_output=True, text=True).stdout.strip()
    assert _deleting_commit_subject(
        gb, base2, onto2, "extra.py") == "D: drop extra"
    # the fallback: no needle, no deletion commit — last touch (the
    # historical behavior, advisory)
    assert _deleting_commit_subject(
        gb, base, onto, "utils.py") == "B: fix typo"


def test_rr17_08_dual_side_findings_merge_by_path():
    """RR17-08: the per-side loop appended a separate finding per
    side — both sides commonly touch the same file, and the
    duplicate path entries were silently collapsed by dict-by-path
    consumers (hiding one side's resurrected blocks) while
    splitting the resurrected line count (probe pre-fix: TWO
    ('app.py', 1-block) findings). ONE finding per path now, the
    sides' blocks merged; the first side's attribution stands."""
    import subprocess
    import tempfile
    from capybase.git_backend import GitBackend
    from capybase.resurrection import scan_resurrections

    d = Path(tempfile.mkdtemp(prefix="rr17-08-"))
    try:  # RR46-53: no /tmp leak on a failing assert
        repo = d / "r"
        repo.mkdir()
        def git(*a):
            return subprocess.run(["git", "-C", str(repo), *a],
                                  check=True, capture_output=True,
                                  text=True)
        git("init", "-q", "-b", "main")
        git("config", "user.email", "t@t")
        git("config", "user.name", "t")
        base = ("def useful():\n    return 1\n\n"
                "def dead_a():\n    do_a()\n    cleanup_a()\n\n"
                "def dead_b():\n    do_b()\n    cleanup_b()\n\n")
        (repo / "app.py").write_text(base)
        git("add", "-A"); git("commit", "-qm", "base")
        base_oid = git("rev-parse", "HEAD").stdout.strip()
        git("branch", "feat")
        (repo / "app.py").write_text(
            "def useful():\n    return 1\n\n"
            "def dead_b():\n    do_b()\n    cleanup_b()\n\n")
        git("add", "-A"); git("commit", "-qm", "onto: remove dead_a")
        onto_oid = git("rev-parse", "HEAD").stdout.strip()
        git("checkout", "-q", "feat")
        (repo / "app.py").write_text(
            "def useful():\n    return 1\n\n"
            "def dead_a():\n    do_a()\n    cleanup_a()\n\n")
        git("add", "-A"); git("commit", "-qm", "feat: remove dead_b")
        rep_oid = git("rev-parse", "HEAD").stdout.strip()
        (repo / "app.py").write_text(base + "# replay\n")
        git("add", "-A"); git("commit", "-qm", "result: resurrects both")
        res_oid = git("rev-parse", "HEAD").stdout.strip()

        findings = scan_resurrections(
            GitBackend(repo), base_oid=base_oid, onto_oid=onto_oid,
            result_oid=res_oid, replayed_oid=rep_oid)
        # ONE finding for app.py carrying BOTH sides' resurrected blocks
        assert [f.path for f in findings] == ["app.py"]   # pre-fix: 2x
        assert len(findings[0].blocks) == 2
        texts = "\n".join(b.text for b in findings[0].blocks)
        assert "do_a()" in texts and "do_b()" in texts
        import shutil
        shutil.rmtree(d)
    finally:
        import shutil as _sh
        _sh.rmtree(d, ignore_errors=True)
def test_rr18_17_the_pickaxe_needle_is_distinctive(tmp_path):
    """RR18-17 (fails pre-fix): the needle was the FIRST NON-BLANK
    line of the deleted block — a deleted helper whose body starts
    with 'pass' or '}' pickaxed a trivial token, and git log -S}
    matches the most recent commit that changed ANY brace count in
    the file, so a cosmetic reformat hijacked the 'removed by'
    attribution exactly as before RR16-47. A needle must be >= 8
    chars and not a structural delimiter; the def line (the
    block's genuinely distinctive text) is what pickaxes."""
    import subprocess
    from capybase.git_backend import GitBackend
    from capybase.resurrection import _deleting_commit_subject

    repo = tmp_path / "r"
    repo.mkdir()
    def git(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True, text=True)
    git("init", "-q", "-b", "main")
    # the deleted block's FIRST line is 'pass' (trivial)
    (repo / "auth.py").write_text(
        "def keep():\n    return 1\n\n"
        "def legacy_auth_routine():\n    pass\n    return None\n")
    git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t",
                          "commit", "-qm", "base")
    base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    (repo / "auth.py").write_text("def keep():\n    return 1\n")
    git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t",
                          "commit", "-qm", "A: deprecate auth routine")
    # a LATER cosmetic commit whose edit changes a 'pass' count in
    # the same file — the trivial-token hijacker
    (repo / "auth.py").write_text(
        "def keep():\n    pass\n    return 1\n")
    git("add", "-A"); git("-c", "user.email=t@t", "-c", "user.name=t",
                          "commit", "-qm", "B: reformat handlers")
    onto = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo,
                          capture_output=True, text=True).stdout.strip()
    gb = GitBackend(repo)
    # the def line is the needle that names A despite B touching a
    # 'pass' last — the pre-fix first-non-blank ('pass') named B
    assert _deleting_commit_subject(
        gb, base, onto, "auth.py",
        needle="def legacy_auth_routine():") == "A: deprecate auth routine"
    # and the trivial token itself, as a needle, proves the hazard:
    # -Spass names the cosmetic commit
    assert _deleting_commit_subject(
        gb, base, onto, "auth.py",
        needle="pass") == "B: reformat handlers"


def test_rr22_05_dispersed_additions_are_not_convergence():
    """RR22-05 (fails pre-fix): the convergent-add filter compared the
    block's nonblank lines against an unordered SET of the other
    side's added lines — order, contiguity, and multiplicity blind.
    A deleted statement block of COMMON idioms (cursor.close() /
    conn.close() / return None) was silenced as a "convergent
    addition" whenever the other side added those same lines
    DISPERSEDLY in unrelated functions. Convergence now means the
    other side added the block AS A BLOCK: the nonblank sequence
    contiguously in the other side's blob and nowhere in base."""
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        rp = Path(d)
        git(rp, "init", "-q", "-b", "main")
        base = (
            "def process():\n"
            "    open_conn()\n"
            "    cursor.close()\n"
            "    conn.close()\n"
            "    return None\n"
            "    # continue\n"
            "\n"
            "def keep():\n"
            "    return 1\n"
        )
        (rp / "db.py").write_text(base)
        git(rp, "add", "db.py")
        git(rp, "commit", "-q", "-m", "base")
        base_oid = git(rp, "rev-parse", "HEAD").stdout.strip()

        # onto (main): the cleanup deletes the guard statements cleanly
        git(rp, "branch", "feat")
        (rp / "db.py").write_text(
            "def process():\n"
            "    open_conn()\n"
            "    # continue\n"
            "\n"
            "def keep():\n"
            "    return 1\n"
        )
        git(rp, "add", "db.py")
        git(rp, "commit", "-q", "-m", "main: drop the guard")
        onto_oid = git(rp, "rev-parse", "HEAD").stdout.strip()

        # replayed (feat): DISPERSED additions — each guard line added
        # in a DIFFERENT unrelated function, never the block as a unit
        git(rp, "checkout", "-q", "feat")
        (rp / "db.py").write_text(
            "def export_a():\n"
            "    start()\n"
            "    cursor.close()\n"
            "    finish()\n"
            "\n"
            "def export_b():\n"
            "    start()\n"
            "    conn.close()\n"
            "    finish()\n"
            "\n"
            "def export_c():\n"
            "    start()\n"
            "    return None\n"
            "\n"
            "def process():\n"
            "    open_conn()\n"
            "    cursor.close()\n"
            "    conn.close()\n"
            "    return None\n"
            "    # continue\n"
            "\n"
            "def keep():\n"
            "    return 1\n"
        )
        git(rp, "add", "db.py")
        git(rp, "commit", "-q", "-m", "replayed: unrelated error handling")
        replayed_oid = git(rp, "rev-parse", "HEAD").stdout.strip()

        # result: the rebase kept the replayed side's file WHOLE — the
        # guard block (deleted by onto) resurrected inside process()
        (rp / "db.py").write_text(
            "def export_a():\n"
            "    start()\n"
            "    cursor.close()\n"
            "    finish()\n"
            "\n"
            "def export_b():\n"
            "    start()\n"
            "    conn.close()\n"
            "    finish()\n"
            "\n"
            "def export_c():\n"
            "    start()\n"
            "    return None\n"
            "\n"
            "def process():\n"
            "    open_conn()\n"
            "    cursor.close()\n"
            "    conn.close()\n"
            "    return None\n"
            "    # continue\n"
            "\n"
            "def keep():\n"
            "    return 1\n"
        )
        git(rp, "add", "db.py")
        git(rp, "commit", "-q", "--allow-empty",
            "-m", "result: kept replayed whole")
        result_oid = git(rp, "rev-parse", "HEAD").stdout.strip()

        g = GitBackend(rp)
        findings = scan_resurrections(
            g, base_oid=base_oid, onto_oid=onto_oid,
            result_oid=result_oid, replayed_oid=replayed_oid,
            history_depth=0,
        )
        assert findings, (
            "a genuine resurrection must not be silenced by DISPERSED "
            "single-line additions in unrelated functions"
        )
        assert findings[0].path == "db.py"


def test_rr25_20_merged_attribution_order_and_never_raise():
    """RR25-20 (probe verbatim: when BOTH sides resurrect blocks in
    one path, the merge kept the first side's EMPTY
    deleting_commit (the replayed side's 'replayed cleanup of
    def b' silently discarded) and left blocks in side-append
    order [4, 5] against the docstring's largest-first law; a
    backend whose git calls RAISE crashed scan_resurrections —
    against 'They never raise'). The merge fills an empty
    attribution, joins distinct subjects, re-sorts largest-first,
    ambient boolean returns and comment lines never become
    pickaxe needles, and the three unguarded git calls are
    guarded."""
    from capybase.resurrection import scan_resurrections

    class FakeGit:
        def files_changed_between(self, a, b):
            return ["mod.py"]
        def blob_at(self, rev, path):
            base = (b"def a():\n    return 0\n    return 0\n\n"
                    b"def b():\n"
                    b"    unique_deleted_call_in_replayed()\n"
                    b"    second_unique_line_in_replayed()\n"
                    b"    third_unique_line_in_replayed()\n")
            onto = (b"def b():\n"
                    b"    unique_deleted_call_in_replayed()\n"
                    b"    second_unique_line_in_replayed()\n"
                    b"    third_unique_line_in_replayed()\n")
            replayed = b"def a():\n    return 0\n    return 0\n"
            return {"base": base, "onto": onto,
                    "replayed": replayed, "result": base}[rev]
        def blob_sequence(self, base, side, path, max_depth=50):
            return []
        def _run_ok(self, args, what=""):
            if "base..replayed" in args:
                return "replayed cleanup of def b"
            return ""      # the report's shape: onto's side empty

    res = scan_resurrections(
        FakeGit(), base_oid="base", onto_oid="onto",
        result_oid="result", replayed_oid="replayed")
    assert len(res) == 1
    f = res[0]
    # the second side's attribution fills the empty first
    assert f.deleting_commit == "replayed cleanup of def b"
    # largest-first after the merge
    counts = [b.block_line_count for b in f.blocks]
    assert counts == sorted(counts, reverse=True)
    assert counts[0] == max(counts)

    # distinct non-empty subjects both ride (joined)
    class TwoSubjectGit(FakeGit):
        def _run_ok(self, args, what=""):
            return "subject one" if "base..onto" in args \
                else "subject two"
    res2 = scan_resurrections(
        TwoSubjectGit(), base_oid="base", onto_oid="onto",
        result_oid="result", replayed_oid="replayed")
    assert "subject one" in res2[0].deleting_commit
    assert "subject two" in res2[0].deleting_commit

    # never raise: the exploding backend reads the empty list
    class BoomGit:
        def files_changed_between(self, a, b):
            raise RuntimeError("git exploded")
    assert scan_resurrections(
        BoomGit(), base_oid="b", onto_oid="o",
        result_oid="r") == []

    # ambient needles: 'return False' and comment lines never
    # pickaxe (checked through the needle selection in a block
    # whose ONLY long lines are ambient/comment)
    from capybase.resurrection import (
        ResurrectedBlock, _deleting_commit_subject)
    calls = []
    class NeedleGit:
        def _run_ok(self, args, what=""):
            calls.append(args)
            return ""
    # a deleted block of only ambient lines finds no needle ->
    # the empty-subject fallback path (--diff-filter=D + last-touch)
    _deleting_commit_subject(
        NeedleGit(), "b", "o", "f.py", needle="")
    assert any("--diff-filter=D" in a for a in calls)


def test_scan_flags_a_resurrection_of_a_legacy_encoded_block(tmp_path):
    """A deleted block carrying bytes that are not UTF-8 (latin-1 or GBK
    source). The scan's own blob reader decodes surrogateescape, so the
    block's lines carry faithful surrogates. The history walker
    replace-decoded the blobs it compares those lines against: every such
    byte became U+FFFD, no line of the block matched its own history, the
    classifier answered "absent" (the deletion predates the merge-base),
    and the scan dropped a real resurrection with no line. Both readers
    now carry the same bytes."""
    repo = tmp_path / "legacy"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    dead = b"".join(b"caf\xe9 line %d = %d\n" % (i, i) for i in range(20))
    base = b"# utility module\n" + dead + b"tail = 1\n"
    (repo / "app.py").write_bytes(base)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "base: add the legacy-encoded block")
    base_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "branch", "feat")
    (repo / "app.py").write_bytes(b"# utility module\ntail = 1\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "main: remove the block")
    onto_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_bytes(base + b"# replay edit\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "result: keeps the block")
    result_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    g = GitBackend(repo)
    # the walker hands the classifier the block's own bytes
    seq = g.blob_sequence(base_oid, onto_oid, "app.py")
    assert "caf\udce9 line 0 = 0" in seq[0]          # pre-fix: U+FFFD
    findings = scan_resurrections(
        g, base_oid=base_oid, onto_oid=onto_oid, result_oid=result_oid,
        history_depth=50)
    assert len(findings) == 1, findings               # pre-fix: none
    assert any(b.extra.get("stability") == "stable" for b in findings[0].blocks)
