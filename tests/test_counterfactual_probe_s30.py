"""S30-85: THE COUNTERFACTUAL PROBE — M13-13's within-horizon
disposition made real: fork at the ONTO side, replay the clean
prefix, realize the ALTERNATIVE at the origin's step, replay the
suffix, observe whether the focal FAILURE materially changed (the
conservative structural rule: the same conflicted paths + the
same marker-hunk counts = unchanged; a vanished conflict, a
different path set, or different hunks = changed; an intermediate
conflict = NOT RUN). The events and the REAL wall-time charge ride
the S30-83 bridge; the teardown through S30-84's lifecycle."""

from __future__ import annotations

import subprocess
import tempfile

import pytest
from pathlib import Path

from capybase.counterfactual_probe import (
    CHANGED,
    UNCHANGED,
    run_counterfactual,
)
from capybase.escalation_snapshot import (
    BRANCH_ATTEMPTED,
    COUNTEREVIDENCE_FOUND,
    DISCARDED,
    SPEC_STARTED,
    BridgedSpeculationJournal,
)
from capybase.rewind_replay import capture_stopped_state
from capybase.series_plan import build_series_plan


def _git(repo, *a, **kw):
    kw.setdefault("check", True)
    return subprocess.run(["git", "-C", str(repo), *a],
                          capture_output=True, text=True, **kw)


def _series(tmp_path, t2_line1="T1"):
    """base -> upstream(line 1) and topic t1(line 4, SEPARATED —
    replays clean; adjacent-line changes CONFLICT in git's merge,
    the fixture's first draft died on exactly that) + t2(line 1,
    the FOCAL conflict)."""
    repo = Path(tempfile.mkdtemp(prefix="s30-85-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")

    def commit(text, msg):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("l1\nl2\nl3\nl4\nl5\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("U1\nl2\nl3\nl4\nl5\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("l1\nl2\nl3\nl4X\nl5\n", "t1")
    commit(f"{t2_line1}\nl2\nl3\nl4X\nl5\n", "t2")
    base = _git(repo, "rev-parse", "main").stdout.strip()
    onto = _git(repo, "rev-parse", "upstream").stdout.strip()
    t1 = _git(repo, "rev-parse", "topic^").stdout.strip()
    plan = build_series_plan(repo, base,
                             _git(repo, "rev-parse",
                                  "topic").stdout.strip())
    return repo, plan, base, onto, t1


def _authoritative(repo):
    """Drive the authoritative stop at t2 and capture its state."""
    _git(repo, "checkout", "-q", "topic")
    r = subprocess.run(
        ["git", "-C", str(repo), "rebase", "upstream"],
        capture_output=True, text=True)
    assert r.returncode != 0
    state = capture_stopped_state(repo)
    # the stop IS the focal pick (the LAST topic commit), the
    # honest fixture, not just any stop
    assert state is not None
    tip = _git(repo, "rev-parse", "topic").stdout.strip()
    assert state.rebase_head == tip
    counts = {}
    for path, _s, _m, _b in state.stages:
        try:
            with open(repo / path, "rb") as fh:
                counts[path] = fh.read().count(b"<<<<<<<")
        except OSError:
            counts[path] = -1
    _git(repo, "rebase", "--abort")
    _git(repo, "checkout", "-q", "main")
    return state, counts


def _run(repo, plan, base, onto, alternative):
    state, counts = _authoritative(repo)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    out = run_counterfactual(
        repo, j, plan, origin_position=0, through_position=1,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text=alternative,
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    return out, j, seen


def test_unchanged_when_the_alternative_leaves_the_failure_alone(
        tmp_path):
    """A line-2 alternative: the focal line-1 conflict reproduces
    identically (the same path, the same hunk count) — UNCHANGED,
    the branch discarded with the honest reason, the charge
    REAL."""
    repo, plan, base, onto, _ = _series(tmp_path)
    out, j, _seen = _run(
        repo, plan, base, onto,
        "U1\nl2\nl3\nl4ALT\nl5\n")   # the prefix + a different
        #                                 # line-4 realization (the
        #                                 # WHOLE-FILE buffer)
    assert out.outcome == UNCHANGED
    assert "structurally unchanged" in out.reason
    # RR50-08: the charge is REAL and bounded — the old `>= 0.0` let a
    # broken charge path (free speculative replays) pass at 0.0; the
    # probe's replay is real git work (probed ~0.011s on this fixture),
    # so the charge must be strictly positive and wall-time plausible
    # (the generous ceiling only catches a stuck-clock / bogus unit)
    assert 0.0 < out.charged < 60.0, out.charged
    kinds = [e.kind for e in j.events()]
    assert kinds == [SPEC_STARTED, BRANCH_ATTEMPTED, DISCARDED]


def test_changed_when_the_alternative_anticipates_the_focal(
        tmp_path):
    """The alternative realizes the focal's own line-1 change at
    the origin: the suffix pick becomes a no-op — the focal
    conflict VANISHES. CHANGED, the counterevidence event carries
    the reason."""
    repo, plan, base, onto, _ = _series(tmp_path)
    out, j, _seen = _run(
        repo, plan, base, onto,
        "T1\nl2\nl3\nl4X\nl5\n")  # the whole-file buffer that
        #                            # anticipates t2's line-1 change
    assert out.outcome == CHANGED
    assert "vanished" in out.reason
    kinds = [e.kind for e in j.events()]
    assert kinds == [SPEC_STARTED, BRANCH_ATTEMPTED, COUNTEREVIDENCE_FOUND]
    assert "vanished" in j.events()[-1].detail


def test_not_run_when_an_intermediate_pick_conflicts(tmp_path):
    """A wholesale-rewrite alternative makes the suffix's own pick
    conflict BEFORE the focal — the counterfactual is NOT RUN
    (M13-11: '' — never a guessed outcome), the branch discarded
    with the reason. Three commits: t2 (line 3 — normally clean)
    between the origin and the focal t3."""
    repo = Path(tempfile.mkdtemp(prefix="s30-85-de-",
                                 dir=str(tmp_path))) / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")

    def commit(text, msg):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
    commit("l1\nl2\nl3\nl4\nl5\nl6\n", "base")
    _git(repo, "checkout", "-q", "-b", "upstream")
    commit("U1\nl2\nl3\nl4\nl5\nl6\n", "u1")
    _git(repo, "checkout", "-q", "main")
    _git(repo, "checkout", "-q", "-b", "topic")
    commit("l1\nl2\nl3\nl4X\nl5\nl6\n", "t1")   # line 4 — origin
    commit("l1\nl2\nl3\nl4X\nl5Y\nl6\n", "t2")  # line 5 — middle
    commit("T1\nl2\nl3\nl4X\nl5Y\nl6\n", "t3")  # line 1 — focal
    base = _git(repo, "rev-parse", "main").stdout.strip()
    onto = _git(repo, "rev-parse", "upstream").stdout.strip()
    plan = build_series_plan(repo, base,
                             _git(repo, "rev-parse",
                                  "topic").stdout.strip())
    state, counts = _authoritative(repo)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    # the alternative rewrites the file so the intermediate pick
    # dies
    out = run_counterfactual(
        repo, j, plan, origin_position=0, through_position=2,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text="U1\nREWRITTEN\n",
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    assert out.outcome == ""
    assert "not run" in out.reason
    kinds = [e.kind for e in j.events()]
    assert kinds == [SPEC_STARTED, BRANCH_ATTEMPTED, DISCARDED]
    assert "intermediate" in j.events()[-1].detail or \
        "prefix" in j.events()[-1].detail or \
        "no counter-evidence" in j.events()[-1].detail


def test_the_fork_never_disturbs_the_authoritative_repo(tmp_path):
    """The authoritative repo's refs and worktree are untouched by
    the probe (the S30-84b live-shape law, at the probe's door)."""
    repo, plan, base, onto, t1 = _series(tmp_path)
    before = _git(repo, "rev-parse", "topic").stdout.strip()
    _run(repo, plan, base, onto, "l1\nl2ALT2\nl3\n")
    assert _git(repo, "rev-parse", "topic").stdout.strip() == before
    assert (repo / "a.py").read_text() == "l1\nl2\nl3\nl4\nl5\n"
    assert not (repo.parent / "spec").exists() or not any(
        (repo.parent / "spec").iterdir())


def test_missing_authoritative_counts_read_not_run(tmp_path):
    """THE S30-85b HONESTY FIX: a MISSING authoritative count must
    read NOT RUN — declaring CHANGED would assert a material
    change on NO evidence (M13-11's never-guessed law)."""
    repo, plan, base, onto, _ = _series(tmp_path)
    state, counts = _authoritative(repo)
    counts.pop("a.py")             # the evidence went missing
    j = BridgedSpeculationJournal("sess", lambda e: None)
    out = run_counterfactual(
        repo, j, plan, origin_position=0, through_position=1,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text="U1\nl2\nl3\nl4ALT\nl5\n",
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    assert out.outcome == ""
    assert "incomplete" in out.reason
    assert [e.kind for e in j.events()] == [
        SPEC_STARTED, "branch_attempted", "discarded"]


def test_the_attempt_event_names_the_probe_semantics(tmp_path):
    """THE S30-85b AUDIT FIX: the fork's attempt event names the
    ONTO (its actual fork point), the ORIGIN, and the THROUGH —
    never lets the default detail call an onto an origin."""
    repo, plan, base, onto, t1 = _series(tmp_path)
    state, counts = _authoritative(repo)
    seen = []
    j = BridgedSpeculationJournal("sess", seen.append)
    run_counterfactual(
        repo, j, plan, origin_position=0, through_position=1,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text="U1\nl2\nl3\nl4ALT\nl5\n",
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    detail = seen[1].detail   # [0] is the minted birth event
    assert f"onto {onto[:12]}" in detail
    assert f"origin {t1[:12]}" in detail
    assert "counterfactual probe" in detail


def test_the_changed_outcome_is_an_adoption_candidate(tmp_path):
    """S30-87: THE ADOPTION-CANDIDATE HANDOFF — a vanished failure
    keeps its BOOKMARK (the trajectory survives the teardown; the
    worktree still goes), the outcome carries the trajectory TIP
    (== the kept ref's target) and the per-ITEM steps (the PLAN's
    commit identities, all locally valid — the focal's clean
    completion is the failing item now accepted — exactly what
    verify_prefix consumes). The UNCHANGED shape keeps nothing."""
    repo, plan, base, onto, _ = _series(tmp_path)
    state, counts = _authoritative(repo)
    j = BridgedSpeculationJournal("sess", lambda e: None)
    # the anticipating alternative — the vanished-failure shape
    out = run_counterfactual(
        repo, j, plan, origin_position=0, through_position=1,
        onto_oid=onto, base_oid=base, path="a.py",
        alternative_text="T1\nl2\nl3\nl4X\nl5\n",
        authoritative_state=state,
        authoritative_counts=counts,
        worktree_root=repo.parent / "spec")
    assert out.outcome == CHANGED
    # the bookmark SURVIVES and names the trajectory's tip
    assert out.trajectory_tip
    got = _git(repo, "rev-parse", out.ref).stdout.strip()
    assert got == out.trajectory_tip
    assert not Path(repo.parent / "spec" / "0000").exists()
    # the steps are the plan's ITEM identities, all valid, the
    # focal included
    assert [sha for sha, _v in out.steps] == \
        [plan.commits[0].sha, plan.commits[1].sha]
    assert all(v for _s, v in out.steps)
    # the UNCHANGED shape keeps nothing (the same fixture with the
    # neutral alternative)
    repo2, plan2, base2, onto2, _ = _series(tmp_path)
    state2, counts2 = _authoritative(repo2)
    j2 = BridgedSpeculationJournal("s2", lambda e: None)
    out2 = run_counterfactual(
        repo2, j2, plan2, origin_position=0, through_position=1,
        onto_oid=onto2, base_oid=base2, path="a.py",
        alternative_text="U1\nl2\nl3\nl4ALT\nl5\n",
        authoritative_state=state2,
        authoritative_counts=counts2,
        worktree_root=repo2.parent / "spec")
    assert out2.outcome == UNCHANGED
    assert out2.trajectory_tip == "" and out2.steps == ()
    assert _git(repo2, "rev-parse", "--verify",
                "refs/capybase/spec/s2/0000",
                check=False).returncode != 0


def test_a_failed_repoint_withholds_the_candidate(tmp_path):
    """THE S30-87b REVIEW FIX: the kept bookmark's re-point to the
    trajectory tip is CHECKED — a failure leaves the bookmark at
    the ONTO (the adoption seat would switch the authoritative
    branch to the WRONG commit). The stale bookmark is DELETED and
    the candidate facts are WITHHELD (the CHANGED observation
    itself stands; the reason names the degradation)."""
    import capybase.counterfactual_probe as cp
    repo, plan, base, onto, _ = _series(tmp_path)
    state, counts = _authoritative(repo)
    orig = cp._git

    def sabotaged(worktree, *a):
        # fail ONLY the re-point (the plant call passes the ONTO
        # as its target; the re-point passes the tip)
        if (len(a) == 3 and a[0] == "update-ref"
                and str(a[1]).startswith("refs/capybase/spec/")
                and a[2] != onto):
            import subprocess as _sp
            return _sp.CompletedProcess(args=a, returncode=1)
        return orig(worktree, *a)

    cp._git = sabotaged
    try:
        j = BridgedSpeculationJournal("sess", lambda e: None)
        out = run_counterfactual(
            repo, j, plan, origin_position=0, through_position=1,
            onto_oid=onto, base_oid=base, path="a.py",
            alternative_text="T1\nl2\nl3\nl4X\nl5\n",
            authoritative_state=state,
            authoritative_counts=counts,
            worktree_root=repo.parent / "spec")
    finally:
        cp._git = orig
    assert out.outcome == CHANGED      # the observation stands
    assert out.ref == ""               # no bookmark offered
    assert out.trajectory_tip == "" and out.steps == ()
    assert "withheld" in out.reason
    # and NO stale bookmark lingers at the onto
    assert _git(repo, "for-each-ref", "refs/capybase/spec/",
                check=True).stdout.strip() == ""


def test_rr16_46_the_alternative_write_is_locale_proof(tmp_path):
    """RR16-46: the alternative staging opened its target with a
    BARE open("w") — the encoding follows the locale, and LC_ALL=C
    CI runners resolved it to ASCII, so the first non-ASCII byte in
    an alternative (an author's name, a copyright symbol) raised
    UnicodeEncodeError and crashed the speculative fork. The write
    is explicit UTF-8 now; the pin runs under a real C-locale child
    so the locale dependence is exercised, not assumed away."""
    import subprocess
    import sys
    from pathlib import Path

    # ASCII-only child source (the C-locale command line cannot
    # carry the non-ASCII payload); the text is built from escapes.
    script = tmp_path / "child.py"
    script.write_text(
        "from pathlib import Path\n"
        "src = Path('src/capybase/counterfactual_probe.py')"
        ".read_text(encoding='utf-8')\n"
        "assert 'open(target, \"w\", encoding=\"utf-8\")' in src, "
        "'the staging write lost its encoding'\n"
        "text = 'Ren\\xe9 M\\xfcller'\n"
        "try:\n"
        "    open('/tmp/rr16-46-pin-bare.txt', 'w').write(text)\n"
        "    bare_ok = True\n"
        "except UnicodeEncodeError:\n"
        "    bare_ok = False\n"
        "open('/tmp/rr16-46-pin-fixed.txt', 'w',"
        " encoding='utf-8').write(text)\n"
        "fixed = Path('/tmp/rr16-46-pin-fixed.txt').read_bytes()\n"
        "assert fixed == text.encode('utf-8')\n"
        "print('bare-crashes:', not bare_ok)\n"
        "print('fixed-writes-utf8: True')\n",
        encoding="ascii")
    out = subprocess.run(
        [sys.executable, str(script)], capture_output=True,
        text=True, cwd=Path(__file__).resolve().parent.parent,
        env={"LC_ALL": "C", "LANG": "C", "PATH": "/usr/bin:/bin",
             "PYTHONUTF8": "0", "HOME": "/tmp"})
    assert out.returncode == 0, out.stderr
    assert "bare-crashes: True" in out.stdout, (
        "the C-locale child did not reproduce the bare-open disease "
        f"(stdout={out.stdout!r}) — the pin's premise is gone")
    assert "fixed-writes-utf8: True" in out.stdout


def test_rr19_08_identical_alternative_declines_not_crashes(tmp_path):
    """RR19-08 leg 1 (fails pre-fix): an alternative identical to
    the fork state is a no-op commit — git exits 1 ('nothing to
    commit, working tree clean') and the probe RAISED RuntimeError
    through the recovery loop (probe pre-fix verbatim). It is not
    an error: an identical tree replays the authoritative
    trajectory identically, so the focal conflict cannot vanish —
    the probe now declines with the named class (more exact AND
    cheaper than --allow-empty re-running the suffix)."""
    repo, plan, base, onto, _ = _series(tmp_path)
    out, j, _seen = _run(repo, plan, base, onto,
                         "U1\nl2\nl3\nl4X\nl5\n")  # == fork state
    assert out.outcome == ""
    assert "not a distinct alternative" in out.reason
    assert [e.kind for e in j.events()] == [SPEC_STARTED, BRANCH_ATTEMPTED,
                                            DISCARDED]
    # distinct alternatives keep their verdicts (controls)
    out2, _, _ = _run(repo, plan, base, onto, "U1\nl2\nl3\nl4A\nl5\n")
    assert out2.outcome == UNCHANGED
    out3, _, _ = _run(repo, plan, base, onto, "T1\nl2\nl3\nl4X\nl5\n")
    assert out3.outcome == CHANGED


def test_rr19_08_failed_worktree_init_leaves_no_ref_or_dir(tmp_path):
    """RR19-08 leg 2: a failed worktree INIT previously deleted the
    ref but left any partial directory (and the admin entry) — the
    leave-no-trace law (S30-79) now applies at init: rmtree + a
    best-effort `worktree prune`, then the original raise."""
    import subprocess

    from capybase.escalation_snapshot import SpeculationJournal
    from capybase.speculative_branch import open_speculative_branch

    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "f").write_text("x\n")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "base")
    root = tmp_path / "spec"
    root.write_text("i am a file, not a directory\n")  # mkdir fails
    j = SpeculationJournal("s")
    with pytest.raises(Exception):
        open_speculative_branch(repo, j, "HEAD", root)
    refs = subprocess.run(
        ["git", "for-each-ref", "refs/capybase/spec"],
        cwd=repo, capture_output=True, text=True).stdout.strip()
    assert refs == ""


def test_rr23_31_infrastructure_failures_raise_and_leave_no_trace(
        tmp_path):
    """RR23-31 DISPOSITIONED OBSERVATION-FALSE (green both sides —
    a freeze, not a fix): the report claimed a staging/commit
    failure raised RuntimeError PAST close_speculative_branch,
    leaking the worktree, its .git/worktrees registration, and the
    spec ref. The live code carries the except-BaseException belt
    at run_counterfactual's tail (leave-no-trace on a crash: the
    branch closes discarded, THEN the exception re-raises) — probe
    live: an index-lock 'git add' failure raised AND the spec root,
    the worktree registration, and every refs/capybase/spec ref
    were GONE. This pin freezes that law against regression; the
    raise itself is the fail-loud doctrine for BROKEN
    INFRASTRUCTURE (the orchestrator's catch journals it as
    series_recovery_error — a decline outcome would file a broken
    git as a normal probe verdict; fail-closed is for epistemic
    states, not broken tools)."""
    from unittest.mock import patch

    from capybase.counterfactual_probe import _git, run_counterfactual

    repo, plan, base, onto, _t1 = _series(tmp_path)
    state, counts = _authoritative(repo)
    j = BridgedSpeculationJournal("sess", lambda e: None)
    spec_root = repo.parent / "spec"

    real_git = _git

    class _Fail:
        returncode = 1
        stdout = ""
        stderr = ("fatal: Unable to create '.git/index.lock': "
                  "File exists")

    def failing(worktree, *args):
        if args[:1] == ("add",):
            return _Fail()
        return real_git(worktree, *args)

    with patch("capybase.counterfactual_probe._git",
               side_effect=failing):
        with pytest.raises(RuntimeError):
            run_counterfactual(
                repo, j, plan, origin_position=0,
                through_position=1, onto_oid=onto, base_oid=base,
                path="a.py",
                alternative_text="ALT\nl2\nl3\nl4X\nl5\n",
                authoritative_state=state,
                authoritative_counts=counts,
                worktree_root=spec_root)
    # leave-no-trace: worktree dir, registration, and refs all gone
    assert not spec_root.exists()
    wt = subprocess.run(
        ["git", "-C", str(repo), "worktree", "list"],
        capture_output=True, text=True).stdout
    assert str(repo) in wt and str(spec_root) not in wt
    refs = subprocess.run(
        ["git", "-C", str(repo), "for-each-ref",
         "refs/capybase/spec"],
        capture_output=True, text=True).stdout.strip()
    assert refs == ""

    # the commit-failure leg rides the SAME belt — the unconfigured
    # identity failure the report names
    class _IdentityFail:
        returncode = 1
        stdout = ""
        stderr = ("*** Please tell me who you are.\n*** Fatal: "
                  "empty ident name")

    def failing_commit(worktree, *args):
        if args[:1] == ("commit",):
            return _IdentityFail()
        return real_git(worktree, *args)

    with patch("capybase.counterfactual_probe._git",
               side_effect=failing_commit):
        with pytest.raises(RuntimeError):
            run_counterfactual(
                repo, j, plan, origin_position=0,
                through_position=1, onto_oid=onto, base_oid=base,
                path="a.py",
                alternative_text="ALT\nl2\nl3\nl4X\nl5\n",
                authoritative_state=state,
                authoritative_counts=counts,
                worktree_root=spec_root)
    assert not spec_root.exists()
    refs2 = subprocess.run(
        ["git", "-C", str(repo), "for-each-ref",
         "refs/capybase/spec"],
        capture_output=True, text=True).stdout.strip()
    assert refs2 == ""
