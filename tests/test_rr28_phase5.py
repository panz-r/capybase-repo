"""REVIEW-REPORT-16 / Round 28 Phase 5 — bounded execution (RF-687's
named-wall pattern) and telemetry honesty: the plumbing waits get
walls that breach into named refusals, and the capped reader delivers
the contract its docstring promises."""
from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def live_mod():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_rr28", Path(__file__).parent.parent /
        "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_rr28"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


def test_rr28_12_promisor_fetch_wall_breaches_into_the_refusal(
        tmp_path, monkeypatch):
    """RR28-12 (fails pre-fix at harness timeout): the batch check
    performs the promisor's OWN lazy fetch (network-capable when the
    promisor is a remote); a stalled promisor (dead VPN, hung mirror)
    wedged the partial-clone gate until the case wall burned — the
    exact shape R34-F2 eliminated for probes. The env-overridable
    wall breaches into the named refusal the failure branch already
    carries. The stall is simulated at the reader's deadline — the
    wall lives in the bounded runner's expiry now (group kill, drain,
    the expired flag the refusal reads); the env wall's REACH and the
    named refusal are pinned live."""
    import subprocess
    repo = tmp_path / "r"
    repo.mkdir()
    from tests.conftest import git
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-q", "-m", "b")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()

    from capybase import materialization as M
    from capybase import process_hygiene as _ph
    real_reader = _ph.capped_communicate

    seen_timeout = {}
    def stalled_read(proc, cmd, timeout, deadline, **k):
        if "cat-file" in cmd:
            seen_timeout["wall"] = timeout
            # the stalled promisor: the read never returns inside the
            # wall — force the deadline arm the real stall reaches,
            # through the runner's own expiry machinery (the group
            # kill, the drain, the expired flag the refusal reads)
            return real_reader(proc, cmd, timeout,
                               _ph.time.monotonic(), **k)
        return real_reader(proc, cmd, timeout, deadline, **k)

    monkeypatch.setattr(_ph, "capped_communicate", stalled_read)
    monkeypatch.setenv("CAPYBASE_PROMISOR_FETCH_WALL", "0.5")
    ok, reason = M._ensure_series_objects(str(repo), head, head, head)
    assert ok is False
    assert "lazy fetch breached the wall" in reason, reason
    assert seen_timeout.get("wall") == 0.5  # the env wall reached the run
    monkeypatch.undo()  # restore for the control
    ok2, _ = M._ensure_series_objects(str(repo), head, head, head)
    assert ok2 is True  # control: a healthy clone passes the gate


def test_rr28_18_git_backend_default_wall_and_escape_hatch(
        tmp_path, monkeypatch):
    """RR28-18 (fails pre-fix — unbounded): the backend's constructor
    default was 0 (uncapped) while the module advertises the
    capability and the env honors user global config — a blocking
    core.hooksPath hook had NO wall anywhere. The default now comes
    from CAPYBASE_GIT_WALL; an explicit timeout_seconds=0 stays the
    documented uncapped escape hatch."""
    import subprocess
    repo = tmp_path / "r"
    repo.mkdir()
    from tests.conftest import git
    git(repo, "init", "-q", "-b", "main")

    from capybase.git_backend import GitBackend
    real_run = subprocess.run

    def stalled(cmd, *a, **k):
        raise subprocess.TimeoutExpired(cmd, k.get("timeout") or 1)

    monkeypatch.setenv("CAPYBASE_GIT_WALL", "0.5")
    gb = GitBackend(str(repo))
    assert gb.timeout_seconds == 0.5
    monkeypatch.setattr("capybase.git_backend.subprocess.run", stalled)
    r = gb._run(["status"])
    assert r.ok is False
    assert "timed out" in (r.stderr or "")
    # the explicit escape hatch stays uncapped
    monkeypatch.setattr("capybase.git_backend.subprocess.run", real_run)
    fast = GitBackend(str(repo), timeout_seconds=0)
    assert fast.timeout_seconds == 0
    assert fast._run(["rev-parse", "--git-dir"]).ok is True


def test_rr28_19_target_probe_loop_rides_the_phase_wall(live_mod):
    """RR28-19 (fails pre-fix — unguarded): the conditional
    target-probe loop (only after all three main probes pass) ran up
    to ~3 sides x the run wall per suffix PAST the phase budget the
    census's accounting assumes. The loop now checks the same clock
    at its top and skips with a census-visible reason."""
    import time as _time
    mod = live_mod
    # the wall constants exist and are env-overridable (R34-F2)
    assert mod._TOOLCHAIN_PROBE_PHASE_WALL > 0
    # the source carries the check inside the target-probe loop
    src = Path(mod.__file__).read_text()
    i = src.find("target_probe = None")
    # the target loop: the family's registered per-file build where it has
    # one, else the bare object target under both suffixes
    j = src.find("for cmd in ((_object_gate,) if _object_gate")
    assert 0 < i < j, "the target loop follows the probe"
    k = src.find("_TOOLCHAIN_PROBE_PHASE_WALL", j)
    assert 0 < j < k, "phase-wall check must sit in the target loop"


def test_rr28_20_vanishing_journal_survives_the_sweep(tmp_path,
                                                      monkeypatch):
    """RR28-20 (fails pre-fix — the sweep dies): a journal deleted
    between glob and the sort key's stat() raised FileNotFoundError
    out of the WHOLE multi-root sweep — the TOCTOU shape RR23-24
    fixed one layer down (the tolerant reader). Vanished candidates
    sort last; the sweep completes; the healthy journal still
    aggregates."""
    root = tmp_path / "cands"
    sess = root / "s1"
    sess.mkdir(parents=True)
    (sess / "journal.jsonl").write_text(
        '{"event_type": "patch_map_partial"}\n')

    from capybase.patch_map import stats as S

    class _Vanishing(Path):
        def stat(self, *a, **k):
            raise FileNotFoundError(str(self))

    gone = _Vanishing(root / "s2" / "journal.jsonl")
    real_glob = Path.glob

    def fake_glob(self, pat):
        yield from real_glob(self, pat)
        if pat.endswith("journal.jsonl"):
            yield gone

    monkeypatch.setattr(Path, "glob", fake_glob)
    # aggregate_roots is the tolerant sweep; it must not raise and
    # the healthy journal still aggregates (one session folded)
    out = S.aggregate_roots([root])
    assert out is not None
    assert out.sessions_scanned >= 1
    assert out.errors >= 0


def test_rr28_21_wall_killed_child_keeps_its_captured_head():
    """RR28-21 (fails pre-fix — the head is dropped): the inner
    deadline raise discarded the accumulated buffers, and the outer
    handler re-attached only the post-kill pipe residue — every
    wall-killed prepare lost the configure output that explains the
    wall. The raise attaches the captured head with the return path's
    truncation rendering; the drain APPENDS instead of replacing."""
    import subprocess
    from capybase.verification import _run_shell_tree
    cmd = (f"{sys.executable} -c \"import sys; "
           f"sys.stdout.write('MARKER-42\\\\n'); sys.stdout.flush(); "
           f"import time; time.sleep(30)\"")
    with pytest.raises(subprocess.TimeoutExpired) as ei:
        _run_shell_tree(cmd, cwd=_ISOLATED_REPO, timeout=2.0)
    assert "MARKER-42" in (ei.value.stdout or ""), repr(ei.value.stdout)


# NEVER pin a bare /tmp repo/cwd: git then creates /tmp/.git and
# pollutes the host's shared tmp ancestry for unrelated tooling.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
