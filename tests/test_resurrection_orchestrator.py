"""Integration tests for the orchestrator's silent-resurrection stop.

The end-of-rebase scan runs after a clean rebase and compares the result against
content the target branch deleted. These build a repo whose trees express a
resurrection (target deleted a block; the result re-added it) and assert that
the orchestrator's scan finds it and the ``stop`` policy halts before declaring
success. They exercise the orchestrator methods directly (the scan + handler),
decoupled from whether a particular ``git rebase`` happens to auto-resolve
cleanly — git's diff3 heuristics are inconsistent there, which is exactly why a
dedicated scan is needed.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.session import SessionPaths

from tests.conftest import git


def _make_resurrection_repo(repo: Path) -> dict:
    """A repo whose trees express a resurrection (decoupled from git rebase).

      base   : app.py with dead()
      main   : deletes dead() (the cleanup) — the deletion intent
      result : a commit (off base) that keeps dead() — the resurrected tree
    """
    base = (
        "def useful():\n    return 1\n\n"
        "def dead():\n    do_thing()\n    cleanup()\n\n"
    )
    (repo / "app.py").write_text(base)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "base")

    git(repo, "branch", "feat")  # keep base reachable for merge-base
    (repo / "app.py").write_text("def useful():\n    return 1\n\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "main: delete dead() cleanup")
    main_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    # The replayed branch ALSO deletes dead() — so when the result tree
    # re-adds it, the resurrection is explained by NEITHER side.
    # (RR-F-32: the old full-blob provenance check downgraded EVERY
    # genuine resurrection of carried content — this fixture had to be
    # written around that with the double deletion; the natural shape
    # now has its own pin at the file's end.)
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text("def useful():\n    return 1\n\n# replayed edit\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "replayed: delete dead() too + edit")
    start_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    (repo / "app.py").write_text(base + "# replayed edit\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "result: resurrects dead()")
    result_oid = git(repo, "rev-parse", "HEAD").stdout.strip()

    # RR57-84: the key once said "base_oid" while carrying the
    # REPLAYED-branch head (start_oid) — a name/payload inversion at
    # the fixture's own seam; renamed to what it is.
    return {
        "start_oid": start_oid, "onto_oid": main_oid,
        "result_oid": result_oid,
    }


def _orch(repo: Path, *, policy: str = "stop") -> Orchestrator:
    cfg = Config()
    cfg.validation.enable_resurrection_detection = True
    cfg.validation.resurrection_policy = policy
    orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
    orch.paths = SessionPaths("t", repo_root=repo)
    return orch


def test_resurrection_scan_finds_the_resurrection(tmp_path):
    # RR57-84: anchored under tmp_path (RR46-34's discipline)
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        ctx = _make_resurrection_repo(repo)
        orch = _orch(repo)
        findings = orch._resurrection_scan(
            start_oid=ctx["start_oid"],
            onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"],
            backup_ref="capybase/backup/x",
        )
        # The genuine-resurrection fixture (dead() deleted by BOTH sides,
        # re-added by the result) can yield multiple adjacent blocks on the
        # one path — all findings are app.py blocks from the dead() cleanup.
        assert findings
        assert all(f.path == "app.py" for f in findings)
        assert any("delete dead()" in f.deleting_commit for f in findings)


def test_stop_policy_escalates_and_writes_bundle(tmp_path):
    # RR57-84: anchored under tmp_path (RR46-34's discipline)
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        ctx = _make_resurrection_repo(repo)
        orch = _orch(repo, policy="stop")
        findings = orch._resurrection_scan(
            start_oid=ctx["start_oid"], onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"], backup_ref="capybase/backup/x",
        )
        result = orch._handle_resurrections(
            findings, start_oid=ctx["start_oid"], backup_ref="capybase/backup/x"
        )
        assert result.escalated
        assert "resurrection" in (result.reason or "")
        # A review bundle with the suspected-resurrections section was written.
        bundle = orch.paths.final / "review-bundle.md"
        assert bundle.exists()
        text = bundle.read_text()
        assert "suspected resurrections" in text
        assert "app.py" in text
        assert "delete dead()" in text


def test_warn_policy_does_not_escalate(tmp_path):
    # RR57-84: anchored under tmp_path (RR46-34's discipline)
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        ctx = _make_resurrection_repo(repo)
        orch = _orch(repo, policy="warn")
        findings = orch._resurrection_scan(
            start_oid=ctx["start_oid"], onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"], backup_ref="capybase/backup/x",
        )
        result = orch._handle_resurrections(
            findings, start_oid=ctx["start_oid"], backup_ref="capybase/backup/x"
        )
        assert not result.escalated  # warn continues
        # Bundle still written for post-hoc review.
        bundle = orch.paths.final / "review-bundle.md"
        assert bundle.exists()


def test_scan_disabled_when_feature_off(tmp_path):
    # RR57-84: anchored under tmp_path (RR46-34's discipline)
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        ctx = _make_resurrection_repo(repo)
        cfg = Config()
        cfg.validation.enable_resurrection_detection = False
        orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
        findings = orch._resurrection_scan(
            start_oid=ctx["start_oid"], onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"], backup_ref="capybase/backup/x",
        )
        assert findings == []


def test_lockfiles_are_exempt_from_resurrection_scanning(tmp_path):
    """Cargo.lock/go.sum 'resurrections' are dependency entries reappearing
    after a version bump — mechanical merge noise, not silently-undone code
    deletion (axum-0017: 103-marker Cargo.lock conflict SAFE_STOPped the
    rebase on 143 lines of version pins). The scan must not produce findings
    for a lockfile, while the SAME content shape in a code file still does.
    """
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        # Build the genuine-resurrection shape twice: as Cargo.lock
        # (exempt) and as app.py (flagged).
        for fname, expect_findings in (("Cargo.lock", False), ("app.py", True)):
            repo = Path(d) / fname
            repo.mkdir(parents=True)
            git(repo, "init", "-q", "-b", "main")
            base = (
                "[[package]]\nname = \"a\"\n"
                "def dead():\n    do_thing()\n    cleanup()\n" * 3
            )
            (repo / fname).write_text(base)
            git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "base")
            base_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
            git(repo, "branch", "feat")
            (repo / fname).write_text("[[package]]\nname = \"a\"\n" * 3)
            git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "main: delete")
            main_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
            git(repo, "checkout", "-q", "feat")
            (repo / fname).write_text(base.replace("cleanup()", "cleanup2()"))
            git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "replayed: delete too + edit")
            start_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
            (repo / fname).write_text(base)  # resurrect dead() wholesale
            git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "result: resurrect")
            result_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
            cfg = Config()
            cfg.validation.enable_resurrection_detection = True
            cfg.validation.resurrection_policy = "stop"
            orch = Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)
            orch.paths = SessionPaths("t", repo_root=repo)
            findings = orch._resurrection_scan(
                start_oid=start_oid, onto_oid=main_oid,
                result_oid=result_oid, backup_ref="capybase/backup/x",
            )
            assert bool(findings) is expect_findings, (
                f"{fname}: expected findings={expect_findings}, got {findings}")


# ---------------------------------------------------------------------------
# P5 v2 (sprint-22): resolved-file provenance downgrade.
# ---------------------------------------------------------------------------

def _emits(orch) -> list[tuple[str, dict]]:
    """Capture journal emits by wrapping (config-independent)."""
    events: list[tuple[str, dict]] = []
    orig = orch.journal.emit

    def _cap(event_type, payload=None, **kwargs):
        events.append((event_type, dict(payload or {})))
        return orig(event_type, payload, **kwargs)

    orch.journal.emit = _cap
    return events

def test_resolved_file_provenance_downgrades_stop_to_warn(tmp_path):
    """A flagged path the session explicitly resolved and validated is an
    explicit merge choice, not a silent undo — stop downgrades to warn."""
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        ctx = _make_resurrection_repo(repo)
        orch = _orch(repo, policy="stop")
        orch._resolved_validated_paths = {"app.py"}
        findings = orch._resurrection_scan(
            start_oid=ctx["start_oid"], onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"], backup_ref="capybase/backup/x",
        )
        assert findings
        events = _emits(orch)
        result = orch._handle_resurrections(
            findings, start_oid=ctx["start_oid"], backup_ref="capybase/backup/x"
        )
        assert not result.escalated
        downgrades = [e for e in events
                      if e[0] == "resurrection_downgrade"]
        assert downgrades, "resolved-file provenance should downgrade"
        assert "resolved-file provenance" in downgrades[0][1]["reason"]


def test_untouched_file_keeps_hard_stop(tmp_path):
    """Findings in files the session never resolved keep the hard stop —
    that is the truly silent restoration class."""
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        ctx = _make_resurrection_repo(repo)
        orch = _orch(repo, policy="stop")
        # No _resolved_validated_paths: the session resolved nothing.
        findings = orch._resurrection_scan(
            start_oid=ctx["start_oid"], onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"], backup_ref="capybase/backup/x",
        )
        result = orch._handle_resurrections(
            findings, start_oid=ctx["start_oid"], backup_ref="capybase/backup/x"
        )
        assert result.escalated
        assert not [e for e in _emits(orch)
                    if e[0] == "resurrection_downgrade"]


def test_partial_resolution_keeps_hard_stop(tmp_path):
    """ALL flagged paths must be resolved+validated — a finding in an
    untouched file blocks the downgrade even if others are covered."""
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        ctx = _make_resurrection_repo(repo)
        orch = _orch(repo, policy="stop")
        orch._resolved_validated_paths = {"some/other/file.py"}
        findings = orch._resurrection_scan(
            start_oid=ctx["start_oid"], onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"], backup_ref="capybase/backup/x",
        )
        result = orch._handle_resurrections(
            findings, start_oid=ctx["start_oid"], backup_ref="capybase/backup/x"
        )
        assert result.escalated


# ---------------------------------------------------------------------------
# RR-F-32: the natural resurrection shape stops; replayed-AUTHORED content
# never reaches the handler (the scan's convergent-add filter owns it).
# ---------------------------------------------------------------------------


def _natural_shape_repo(repo: Path) -> dict:
    """The report's mechanism: onto deleted dead(); the replayed branch
    forked BEFORE the cleanup, never touched dead(), and made only an
    UNRELATED edit — its blob carries the dead code by definition."""
    base = (
        "def useful():\n    return 1\n\n"
        "def dead():\n    do_thing()\n    cleanup()\n\n"
    )
    (repo / "app.py").write_text(base)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    (repo / "app.py").write_text("def useful():\n    return 1\n\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "main: delete dead() cleanup")
    main_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    # replayed: UNRELATED edit only — dead() carried, never touched
    (repo / "app.py").write_text(
        "# header note\n" + base + "# footer note\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "replayed: unrelated edits")
    start_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "app.py").write_text(
        "# header note\n" + base + "# footer note\n"
        "# dead() resurrected by the merge\n")
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "result: silent resurrection")
    result_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    # RR57-84: start_oid is the REPLAYED head, not the base (the
    # name/payload inversion fixed at the sibling fixture too)
    return {"start_oid": start_oid, "onto_oid": main_oid,
            "result_oid": result_oid}


def test_rr_f32_natural_carried_resurrection_stops(tmp_path):
    """RR-F-32's core: the replayed blob carries the dead code by
    definition (it forked before onto's cleanup), so the old full-blob
    coverage check read ~1.0 and downgraded EVERY genuine clean-merge
    resurrection to warn — the stop guard was dead for exactly the
    class it exists to catch. The downgrade arm is removed; the natural
    shape now escalates under the stop policy."""
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        ctx = _natural_shape_repo(repo)
        orch = _orch(repo, policy="stop")
        findings = orch._resurrection_scan(
            start_oid=ctx["start_oid"], onto_oid=ctx["onto_oid"],
            result_oid=ctx["result_oid"], backup_ref="capybase/backup/x",
        )
        assert findings, "the natural shape must still be flagged"
        events = _emits(orch)
        result = orch._handle_resurrections(
            findings, start_oid=ctx["start_oid"],
            backup_ref="capybase/backup/x")
        assert result.escalated, (
            "a carried-content resurrection is NOT replayed's explicit "
            "choice — the stop policy must hold")
        assert not [e for e in events if e[0] == "resurrection_downgrade"]


def test_rr_f32_replayed_authored_content_never_reaches_handler(tmp_path):
    """The other side of the contract: when the replayed side EXPLICITLY
    carried the content as its own restructuring (dead() moved below
    useful() — difflib marks its lines as ADDED relative to base), the
    scan's convergent-add filter drops the block BEFORE a finding forms;
    genuinely-replayed-authored content never reaches the handler at
    all. (This is why the handler-side added-lines re-check the report
    blueprint proposed would be dead code — the scan already owns the
    rule, per block.)"""
    with tempfile.TemporaryDirectory(dir=str(tmp_path)) as d:
        repo = Path(d)
        git(repo, "init", "-q", "-b", "main")
        base = ("def dead():\n    do_thing()\n    cleanup()\n\n\n"
                "def useful():\n    return 1\n")
        (repo / "app.py").write_text(base)
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "base")
        git(repo, "branch", "feat")
        (repo / "app.py").write_text("def useful():\n    return 1\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "main: delete dead()")
        main_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
        git(repo, "checkout", "-q", "feat")
        # replayed REORDERS: dead() now below useful() — its lines are
        # difflib-ADDED relative to base (an explicit restructure)
        (repo / "app.py").write_text(
            "def useful():\n    return 1\n\n\n"
            "def dead():\n    do_thing()\n    cleanup()\n")
        git(repo, "add", "app.py")
        git(repo, "commit", "-q", "-m", "replayed: restructure (move dead)")
        start_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
        result_oid = start_oid  # the result IS replayed's restructured tree
        orch = _orch(repo, policy="stop")
        findings = orch._resurrection_scan(
            start_oid=start_oid, onto_oid=main_oid,
            result_oid=result_oid, backup_ref="capybase/backup/x",
        )
        assert findings == [], (
            "replayed-AUTHORED content is convergent, not a resurrection "
            "finding — the scan's own filter owns the explained class")


def test_run_driven_completion_scan_needs_a_backup_ref():
    """A run()-driven session (the user started the rebase; the lazy
    history path stashed the start and target from rebase-merge state)
    never created a backup branch — the completion scan proceeded on the
    default ``capybase/backup``, a ref that does not exist, and the
    escalation's operator text and review bundle pointed the user at
    it. The scan is rebase()-driven sessions' business: skip it when
    the ref is unset, in the same guard as the start/target check."""
    from types import SimpleNamespace as NS
    orch = Orchestrator.__new__(Orchestrator)
    orch._rebase_start_oid = "0" * 40
    orch._rebase_target = "1" * 40
    # NO _rebase_backup_ref: a run()-driven session never made one
    orch.git = NS(head_oid=lambda: "2" * 40)
    scans = []

    def _scan(**kw):
        scans.append(kw)
        return []

    orch._resurrection_scan = _scan
    out = orch._run_resurrection_on_completion()
    assert out is None
    assert scans == []
