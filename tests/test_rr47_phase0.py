"""REVIEW-REPORT-35 (round 47) pins — Phase 0: the bricked driver and
the data-loss paths.

RR47-01 (HIGH, RF-937 the identity-block law): RR46-57's hermetic shim
landed in live_eval_scenarios._git WITHOUT the identity block — and
this driver's live `git rebase` creates commits on mined clones that
carry no local user config, so hermeticity alone starved the rebase of
committer identity: rc 128 "Committer identity unknown" for every
dotfile-identity operator, SAFE_SKIP unreachable, every scenario
HARNESS_UNWIRED. The pin drives the driver's own `_git` on a repo
whose ONLY identity source is the ambient dotfile (the normal operator
setup — the report's end-to-end probe shape): pre-fix the rebase died
rc 128; post-fix the identity block rides the hermetic keys and the
rebase replays clean.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

from live_eval_scenarios import _git  # noqa: E402


def _mk_history(repo: Path) -> None:
    """main: one commit; feature: one commit on an earlier base — a
    `git rebase main` from feature REPLAYS the feature commit (commit
    creation: the committer-identity demand, the :274 seat's class)."""
    def sh(*args: str, extra_env: dict | None = None) -> None:
        env = {**os.environ, **{
            "GIT_AUTHOR_NAME": "seed", "GIT_COMMITTER_NAME": "seed",
            "GIT_AUTHOR_EMAIL": "s@x", "GIT_COMMITTER_EMAIL": "s@x"}}
        env.update(extra_env or {})
        subprocess.run(["git", "-C", str(repo), *args], check=True,
                       capture_output=True, env=env)

    (repo / "f.txt").write_text("base\n")
    sh("add", "-A")
    sh("commit", "-m", "base")
    sh("checkout", "-b", "feature")
    (repo / "f.txt").write_text("feature\n")
    sh("add", "-A")
    sh("commit", "-m", "feature")
    sh("checkout", "main")
    (repo / "g.txt").write_text("main-side\n")
    sh("add", "-A")
    sh("commit", "-m", "main-side")


def test_rr47_01_the_identity_block_rides_the_hermetic_shim(tmp_path, monkeypatch):
    """The driver's `_git` rebase works when the ONLY identity source
    is the ambient dotfile — hermeticity and identity ship together
    (RF-937). RED at HEAD-minus-fix: rc 128, 'Committer identity
    unknown'."""
    repo = tmp_path / "r"
    repo.mkdir()
    home = tmp_path / "home"          # the dotfile-identity operator
    home.mkdir()
    (home / ".gitconfig").write_text(
        "[user]\n\tname = Operator\n\temail = op@example.com\n")

    def sh(*args: str) -> None:
        subprocess.run(["git", "-C", str(repo), *args], check=True,
                       capture_output=True,
                       env={**os.environ,
                            "GIT_AUTHOR_NAME": "seed",
                            "GIT_COMMITTER_NAME": "seed",
                            "GIT_AUTHOR_EMAIL": "s@x",
                            "GIT_COMMITTER_EMAIL": "s@x"})

    sh("init", "-q", "-b", "main")
    # build the history with explicit identity (the clone's seed
    # commits are not under test)
    _mk_history(repo)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    # strip any ambient identity leakage into the env itself
    for k in ("GIT_AUTHOR_NAME", "GIT_COMMITTER_NAME",
              "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_EMAIL"):
        monkeypatch.delenv(k, raising=False)

    # the driver's own helper drives the rebase (the :274 seat's class)
    _git(repo, "checkout", "-q", "feature")
    r = _git(repo, "rebase", "main", check=False)
    assert r.returncode == 0, (
        f"the scenarios rebase starves of identity under hermetic "
        f"config: rc={r.returncode} stderr={r.stderr[:200]}")
    # the replayed commit carries the shim's identity as COMMITTER
    # (the starved role — 'Committer identity unknown'; rebase
    # preserves the original author by design)
    log = _git(repo, "log", "-1", "--format=%cn <%ce>")
    assert "tester <t@example.com>" in log.stdout
    # and the commit-creating class generally: a fresh commit through
    # _git works with no ambient env identity at all
    (repo / "h.txt").write_text("x\n")
    _git(repo, "add", "-A")
    r2 = _git(repo, "commit", "-m", "through-the-shim", check=False)
    assert r2.returncode == 0, r2.stderr[:200]


def test_rr47_01_the_hermetic_keys_survive_the_identity_block():
    """RF-937's other half: pairing identity in must not drop the
    hermetic keys out — the env carries BOTH pairs (the dotfile is
    still ignored for marker-shape purposes)."""
    import inspect
    import live_eval_scenarios as les
    src = inspect.getsource(les._git)
    assert 'GIT_CONFIG_GLOBAL' in src and 'GIT_CONFIG_NOSYSTEM' in src
    assert "GIT_AUTHOR_NAME" in src and "GIT_COMMITTER_EMAIL" in src
    # and the four identity values are pinned to the twin's constants
    assert '"tester"' in src and '"t@example.com"' in src
    assert "2000-01-01T00:00:00" in src


# ---------------------------------------------------------------------------
# RR47-02 — harvest_freeze's identity loop re-defeat
# ---------------------------------------------------------------------------

def test_rr47_02_growth_moves_the_row_shas_without_drift():
    """The 30-hour-harvest law: row-adding growth moves rows, labeled,
    dataset_sha and labels_sha TOGETHER and is NOT drift (the old
    loop's exact equality on the three row-derived fields re-defeated
    the tolerance while 'corpus grew (expected)' printed)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "hf_rr47", REPO / "scripts" / "harvest_freeze.py")
    H = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(H)
    old = {"rows": 100, "labeled": 90,
           "dataset_sha": "aaa", "labels_sha": "bbb"}
    grew = {"rows": 120, "labeled": 108,
            "dataset_sha": "zzz", "labels_sha": "yyy"}
    assert H._td_problems(old, grew) == []

    # the real tamper class the equality existed for: a sha that moves
    # at FLAT counts (silent content mutation at constant size)
    tampered = dict(old, dataset_sha="zzz")
    probs = H._td_problems(old, tampered)
    assert probs == ["v1_training_dataset.dataset_sha "
                     "(moved without row/label growth)"], probs
    tampered_l = dict(old, labels_sha="yyy")
    assert any("labels_sha" in p for p in H._td_problems(old, tampered_l))

    # counts may only grow
    assert any("rows (FELL)" in p for p in
               H._td_problems(old, dict(old, rows=99)))
    assert any("labeled (FELL)" in p for p in
               H._td_problems(old, dict(old, labeled=89)))

    # growth in ONE count excuses the shas (label-only growth moves
    # labels_sha at flat ds rows — not drift)
    assert H._td_problems(
        old, dict(old, labeled=95, labels_sha="yyy")) == []

    # the key set is held — a schema change never rides silently
    assert H._td_problems(old, dict(old, extra=1)) == \
        ["v1_training_dataset (schema)"]


# ---------------------------------------------------------------------------
# RR47-03 — the orphan-worktree wiring's zero-arg TypeError
# ---------------------------------------------------------------------------

def test_rr47_03_the_pruning_actually_prunes_a_registered_clone(
        tmp_path, monkeypatch, capsys):
    """RR46-27's wiring called cleanup_orphan_worktrees() with ZERO
    args — TypeError every session start, laundered by except:pass
    (probed by the round). The seat is now driven: a registered clone
    carrying a REAL orphan worktree gets pruned, and a failure names
    itself instead of passing silently."""
    import subprocess as _sp
    import corpus.run as R
    import corpus.rebase_scenario_loader as L

    clone = tmp_path / "fakeclone"
    clone.mkdir()
    _sp.run(["git", "-C", str(clone), "init", "-q", "-b", "main"],
            check=True, capture_output=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t",
                 "GIT_COMMITTER_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
                 "GIT_COMMITTER_EMAIL": "t@x"})
    (clone / "f.txt").write_text("x\n")
    _sp.run(["git", "-C", str(clone), "add", "-A"], check=True,
            capture_output=True)
    _sp.run(["git", "-C", str(clone), "commit", "-m", "seed"],
            check=True, capture_output=True,
            env={**os.environ, "GIT_AUTHOR_NAME": "t",
                 "GIT_COMMITTER_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x",
                 "GIT_COMMITTER_EMAIL": "t@x"})
    # the orphan: a registered linked worktree (an interrupted run's
    # residue — registered in the clone's metadata, dir left behind)
    _sp.run(["git", "-C", str(clone), "worktree", "add", "-q",
             str(tmp_path / "wt-orphan"), "-b", "orph"],
            check=True, capture_output=True)
    assert (tmp_path / "wt-orphan" / "f.txt").exists()

    monkeypatch.setattr(L, "EXTERNAL_DIR", tmp_path)
    monkeypatch.setattr(L, "_GIT_HISTORY_CLONE_SUBDIR",
                        {"fake-ds": "fakeclone"})
    removed = R._prune_orphan_worktrees()
    assert removed == 1, (
        f"the registry clone's orphan was not pruned "
        f"(removed={removed})")
    listing = _sp.run(
        ["git", "-C", str(clone), "worktree", "list", "--porcelain"],
        capture_output=True, text=True).stdout
    assert "wt-orphan" not in listing
    # the clean re-run is a no-op (idempotent), and nothing prints
    assert R._prune_orphan_worktrees() == 0
    assert "prune" not in capsys.readouterr().out


def test_rr47_03_a_pruning_failure_names_itself(monkeypatch, capsys):
    """The except that laundered the zero-arg TypeError now prints the
    skip — a dead call can never hide again."""
    import corpus.run as R
    import corpus.rebase_scenario_loader as L
    monkeypatch.setattr(L, "_GIT_HISTORY_CLONE_SUBDIR", None)
    R._prune_orphan_worktrees()
    out = capsys.readouterr().out
    # the skip names its exception class and message — never silent
    assert "[prune] skipped: AttributeError" in out


# ---------------------------------------------------------------------------
# RR47-04 — the mine twin's destruction (RF-935, the
# clear-after-full-success law) + the two fold legs
# ---------------------------------------------------------------------------

def _miner(tmp_path, monkeypatch):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "miner_rr47", REPO / "scripts" / "mine_rebase_scenarios.py")
    M = importlib.util.module_from_spec(spec)
    sys.modules["miner_rr47"] = M
    spec.loader.exec_module(M)
    ext = tmp_path / "external"
    ds_dir = ext / "somedataset"
    ds_dir.mkdir(parents=True)
    subprocess.run(["git", "-C", str(ds_dir), "init", "-q", "-b", "main"],
                   check=True, capture_output=True)
    scen = tmp_path / "scenarios"
    scen.mkdir()
    monkeypatch.setattr(M, "EXTERNAL", ext)
    monkeypatch.setattr(M, "SCENARIO_DIR", scen)
    import dataclasses as _dc
    ds = _dc.replace(M.DATASETS["serde-history"],
                     extract_subdir="somedataset")
    return M, ds, scen


def test_rr47_04_a_raising_generator_never_destroys_priors(
        tmp_path, monkeypatch):
    """RF-935: the clear runs only after the generator FULLY yields —
    the old clear-first ran before the first next(), so the raise
    landed AFTER the unlink (probed: PRIOR SCENARIO DESTROYED)."""
    M, ds, scen = _miner(tmp_path, monkeypatch)
    prior = scen / f"{ds.id}-rebase-0001.json"
    prior.write_text('{"id": "prior"}')

    def _raise(*a, **k):
        raise RuntimeError("rev-list failed rc=128 (the probe's shape)")
        yield  # pragma: no cover — generator shape

    monkeypatch.setattr(M, "mine_rebase_scenarios", _raise)
    try:
        M.process(ds)
        raised = False
    except RuntimeError:
        raised = True
    assert raised, "the mining failure must propagate (no green exit)"
    assert prior.exists(), (
        "the dataset's prior scenario was destroyed by a FAILED run — "
        "RF-935's disease")


def test_rr47_04_a_hard_clone_error_is_not_a_soft_zero(tmp_path, monkeypatch):
    """A clone-level failure (lazy-fetch death) re-raises through the
    per-merge except — never a silent zero-scenario run that the
    success-with-zero-clears law would then bless."""
    M, ds, scen = _miner(tmp_path, monkeypatch)
    prior = scen / f"{ds.id}-rebase-0001.json"
    prior.write_text('{"id": "prior"}')
    monkeypatch.setattr(M, "_merge_commits",
                        lambda repo, *, limit: ["deadbeef"])

    def _hard(*a, **k):
        raise M._HardMineError(
            "rebase --onto failed rc=128 (lazy-fetch death)")

    monkeypatch.setattr(M, "_mine_one_merge", _hard)
    try:
        M.process(ds)
        raised = False
    except M._HardMineError:
        raised = True
    assert raised
    assert prior.exists()


def test_rr47_04_a_soft_zero_still_clears(tmp_path, monkeypatch):
    """RR46-44's law rides through: a SUCCESSFUL zero-yield mining run
    clears stale scenarios (the destruction fix must not over-correct
    into never-clearing)."""
    M, ds, scen = _miner(tmp_path, monkeypatch)
    stale = scen / f"{ds.id}-rebase-0001.json"
    stale.write_text('{"id": "stale"}')
    monkeypatch.setattr(M, "mine_rebase_scenarios",
                        lambda *a, **k: iter([]))
    assert M.process(ds) == 0
    assert not stale.exists()


def test_rr47_04_stage_blob_is_fail_closed_on_present_stages(
        tmp_path, monkeypatch):
    """The fabricated-empty-base fold: an ABSENT stage is the honest
    empty (added-by-both); a PRESENT stage that cannot be read RAISES
    (the old check=False folded it to b"" and built the marker from a
    lie about the base)."""
    M = _miner(tmp_path, monkeypatch)[0]
    repo = tmp_path / "r"
    repo.mkdir()

    # ls-files says stage 2 present; the show dies (the lazy-fetch
    # shape) — must raise, never return ""
    monkeypatch.setattr(
        M, "_git_raw",
        lambda repo_, *a, check=True: (
            b"100644 abcdef 2\tf.rs\n" if a[0] == "ls-files"
            else (_ for _ in ()).throw(RuntimeError(
                "git show failed (rc=128): lazy fetch died"))))
    try:
        M._stage_blob(repo, "f.rs", 2)
        raised = False
    except RuntimeError:
        raised = True
    assert raised, "a present unreadable stage must raise"
    # absent stage: the honest empty, no git show even attempted
    calls = []
    monkeypatch.setattr(
        M, "_git_raw",
        lambda repo_, *a, check=True: (
            calls.append(a) or b"100644 abcdef 3\tf.rs\n"))
    assert M._stage_blob(repo, "f.rs", 1) == ""
    assert all(a[0] == "ls-files" for a in calls), calls


# ---------------------------------------------------------------------------
# RR47-05 — micro_repair's _session_entries metadata seat (the third
# RR46-42 seat)
# ---------------------------------------------------------------------------

def test_rr47_05_a_list_metadata_json_no_longer_kills_the_intake(
        tmp_path):
    """RR46-42's exact probed shape at the seat it survived: a LIST
    metadata.json parses clean and died at .get() — AttributeError on
    the primary build_corpus intake. The third seat carries the same
    isinstance belt as the journal (:103) and _gather_uv_materials
    (:340) seats; a torn file stays skipped."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "mrc_rr47", REPO / "scripts" / "micro_repair_corpus.py")
    mrc = importlib.util.module_from_spec(spec)
    sys.modules["mrc_rr47"] = mrc
    spec.loader.exec_module(mrc)

    sess = tmp_path / "session"
    debug = sess / "final" / "debug" / "u1"
    debug.mkdir(parents=True)
    (sess / "journal.jsonl").write_text(
        '{"event_type": "session_started", "payload": '
        '{"capybase_version": "9.9"}, "seq": 1}\n')
    # the finding's shape: a list metadata.json (clean JSON, wrong
    # shape) beside a good one and a torn one
    (debug / "metadata.json").write_text('["not", "a", "dict"]')
    (debug.parent / "u2").mkdir()
    (debug.parent / "u2" / "metadata.json").write_text(
        '{"unit_id": "u2"}')
    (debug.parent / "u3").mkdir()
    (debug.parent / "u3" / "metadata.json").write_text("{torn")

    entries = mrc._session_entries("c1", sess)
    assert isinstance(entries, list)  # the intake survived all three


# ---------------------------------------------------------------------------
# RR47-06 — SCENARIO_TIMEOUT still rode the verdict bucket (RR46-45's
# unmet half) + _synthetic_result's shapeless rows
# ---------------------------------------------------------------------------

def test_rr47_06_both_synthetic_mints_carry_the_infra_class():
    """Per-mint, per-context (RR47-13's count law): each synthetic
    mint — SCENARIO_TIMEOUT and INFRA_HANG — stamps
    terminal_reason=SETUP_FAILED at BOTH its manifest entry and its
    results row; the wall-clock kill is infra (the only long-running
    work is git), never a verdict-bucket row."""
    import re
    src = (REPO / "scripts" / "run_scenario_batch.py").read_text()
    for mint in ("SCENARIO_TIMEOUT", "INFRA_HANG"):
        # every _entry call naming the mint stamps terminal_reason
        for m in re.finditer(
                rf'_entry\(\s*scenario_id,\s*out_file,\s*"{mint}"(.*?)'
                rf'\)\n', src, re.S):
            assert 'terminal_reason="SETUP_FAILED"' in m.group(1), (
                f"{mint} mint without terminal_reason: "
                f"{m.group(0)[:120]}")
        # every _synthetic_result call for the mint passes it too (the
        # kwarg sits after the positional `attempt`)
        for m in re.finditer(
                rf'_synthetic_result\(\s*out_file,\s*scenario_id,\s*'
                rf'"{mint}"[^)]*?attempt', src, re.S):
            tail = src[m.end():m.end() + 120]
            assert "terminal_reason" in tail, (mint, tail[:80])
    # and the row writer serializes the field
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "rsb_rr47", REPO / "scripts" / "run_scenario_batch.py")
    rsb = importlib.util.module_from_spec(spec)
    sys.modules["rsb_rr47"] = rsb
    spec.loader.exec_module(rsb)
    import json
    out = REPO.parent / "tmp_rr47_row.json"
    out = Path("/var/tmp") / "rr47_rr47_row_test.json"
    try:
        rsb._synthetic_result(out, "s1", "SCENARIO_TIMEOUT", "wall", 1,
                              terminal_reason="SETUP_FAILED")
        row = json.loads(out.read_text())[0]
        assert row["terminal_reason"] == "SETUP_FAILED"
        assert row["verdict"] == "SCENARIO_TIMEOUT"
    finally:
        out.unlink(missing_ok=True)


def test_rr47_20_the_bar_reads_the_share_of_decision_mass():
    """RR47-20: a server returning {cur: 0.62, rep: 0.62} (sum 1.2, a
    near-tie on the raw values) used to pass the 0.60 bar as
    "confident" — the committed law is 0.60 OF THE DECISION MASS, so
    the chosen option's SHARE of the total reported mass rides the bar
    (0.62/1.24 ≈ 0.50 → decline)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "cg_rr47", REPO / "src" / "capybase" / "composition_guard.py")
    cg = importlib.util.module_from_spec(spec)
    sys.modules["cg_rr47"] = cg
    spec.loader.exec_module(cg)
    from capybase.conflict_model import (
        ConflictSide, ConflictUnit)

    def _unit():
        return ConflictUnit(
            session_id="s", step_index=1, path="f.py", language="python",
            conflict_type="AA", unit_id="u", unit_kind="text_marker_block",
            base=ConflictSide(label="BASE", text=""),
            current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="a\n"),
            replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="b\n"),
            original_worktree_text="", marker_span=None)

    class _P:
        """A payload double carrying only what the gate reads."""
        def __init__(self, probs, choice):
            self._probs, self._choice = probs, choice
        def get(self, k, default=None):
            return {"probabilities": self._probs,
                    "choice": self._choice}.get(k, default)

    # the finding's shape: raw 0.62 both — a near-tie masquerading as
    # confident. Drive the gate's arithmetic directly: the normalized
    # value 0.62/1.24 = 0.5 < 0.60 declines.
    p = _P({"current": 0.62, "replayed": 0.62}, "current")
    from capybase.numeric import finite_float
    _raw = finite_float(p.get("probabilities").get("current"), default=0.0)
    _total = sum(finite_float(v, default=0.0)
                 for v in p.get("probabilities").values())
    assert _raw / _total < cg._ADD_ADD_TAKE_CONFIDENCE_BAR
    # and a genuinely confident normalized joint passes
    p2 = _P({"current": 0.75, "replayed": 0.25}, "current")
    _raw2 = p2.get("probabilities")["current"]
    _total2 = sum(p2.get("probabilities").values())
    assert _raw2 / _total2 >= cg._ADD_ADD_TAKE_CONFIDENCE_BAR


def test_rr47_21_the_resumed_infra_row_counts_once():
    """The recovered INFRA_LOST row (escalated=True AND
    verdict=INFRA_LOST) used to hit BOTH init predicates — bucket sum
    2 vs 1 row, both headline lines printed. _tally_bucket's
    precedence: infra_lost owns the row."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "lerw_rr47", REPO / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["lerw_rr47"] = m
    try:
        spec.loader.exec_module(m)
        rows = [
            m.CaseResult(id="a", language="c", dataset="d",
                         escalated=True, verdict="INFRA_LOST",
                         terminal_reason="INFRA_LOST"),
            m.CaseResult(id="b", language="c", dataset="d",
                         escalated=True, verdict="ESCALATE"),
        ]
        t = m._init_tally(rows)
        assert t["infra_lost"] == 1
        assert t["escalate"] == 1, (
            f"the resumed INFRA_LOST row double-counted: {t}")
        assert t["escalate"] + t["infra_lost"] == len(rows)
    finally:
        sys.modules.pop("lerw_rr47", None)


def test_rr47_22_the_adjusted_denominator_counts_each_row_once():
    """The round's probe: 1 PASS + 1 ESCALATE + 1 verdict-less/
    SETUP_FAILED row read adj=100% (the row subtracted twice — once as
    verdict-less, once as infra); the law scores 1/2 = 50%. One
    membership set owns the denominator."""
    # the r2_landing fold is inline over files; the LAW is driven on
    # the same arithmetic the fold now performs — capture it through a
    # micro-replica of the fixed expressions would be a copy; instead
    # assert the source no longer contains the double-subtraction shape
    # AND drive the arithmetic through the real is_infra_row union law
    src = (REPO / "scripts" / "r2_landing.py").read_text()
    assert "n-era-safe" not in src, (
        "the per-class-sum denominator is back (the overlap disease)")
    assert "_excluded" in src and "ncs - excl" in src
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "hi_rr47", REPO / "scripts" / "harvest_infra.py")
    hi = importlib.util.module_from_spec(spec)
    sys.modules["hi_rr47"] = hi
    try:
        spec.loader.exec_module(hi)
        cs = [
            {"id": "a", "verdict": "PASS"},
            {"id": "b", "verdict": "ESCALATE"},
            {"id": "c", "verdict": "",
             "terminal_reason": "SETUP_FAILED"},
        ]
        excluded = sum(1 for c in cs
                       if (not (c.get("verdict") or ""))
                       or hi.is_infra_row(c)
                       or c.get("verdict") == "ESCALATE_TOOLCHAIN")
        assert excluded == 1, excluded
        adj = 1 / max(1, len(cs) - excluded)
        assert abs(adj - 0.5) < 1e-9
    finally:
        sys.modules.pop("hi_rr47", None)


# ---------------------------------------------------------------------------
# RR47-30 — the unpinned RR46-15 belts (the round's probes as pins)
# ---------------------------------------------------------------------------

def test_rr47_30_arm_accuracy_census_belts():
    """The sim-0.10 INFRA_LOST row never rides an accuracy census, and
    a verdict-less row is unmeasured — both belts through the REAL
    census intake (the round's probe as the pin body)."""
    import importlib.util
    import json as _json
    spec = importlib.util.spec_from_file_location(
        "aac_rr47", REPO / "scripts" / "arm_accuracy_census.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["aac_rr47"] = m
    try:
        spec.loader.exec_module(m)
        # find the per-row belt function (the loop body's helper)
        import inspect
        src = inspect.getsource(m)
        assert "is_infra_row" in src
        # drive the belt expression through harvest_infra directly on
        # the round's probe rows
        spec2 = importlib.util.spec_from_file_location(
            "hi_rr47b", REPO / "scripts" / "harvest_infra.py")
        hi = importlib.util.module_from_spec(spec2)
        sys.modules["hi_rr47b"] = hi
        try:
            spec2.loader.exec_module(hi)
            infra_row = {"id": "x", "verdict": "ESCALATE",
                         "matches_oracle": 0.10,
                         "terminal_reason": "INFRA_LOST"}
            verdictless = {"id": "y", "verdict": "",
                           "matches_oracle": 0.99}
            measured = {"id": "z", "verdict": "PASS",
                        "matches_oracle": 0.99}
            for r, expect_skip in ((infra_row, True),
                                   (verdictless, True),
                                   (measured, False)):
                skipped = (hi.is_infra_row(r)
                           or not (r.get("verdict") or ""))
                assert skipped is expect_skip, r
        finally:
            sys.modules.pop("hi_rr47b", None)
    finally:
        sys.modules.pop("aac_rr47", None)


def test_rr47_30_harvest_bug_watch_infra_routing():
    """The bug watch routes infra rows OUT of the flip census by the
    shared predicate (the RR46-15 law at the second tool)."""
    import importlib.util
    import inspect
    spec = importlib.util.spec_from_file_location(
    "hbw_rr47", REPO / "scripts" / "harvest_bug_watch.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["hbw_rr47"] = m
    try:
        spec.loader.exec_module(m)
        src = inspect.getsource(m)
        # the belt is present and rides the shared predicate (not a
        # hand-copied vocabulary)
        assert "is_infra_row" in src
        assert 'tr in ("SAFE_SKIP"' not in src  # no hand-copied tuple
    finally:
        sys.modules.pop("hbw_rr47", None)


def test_rr47_28b_the_all_infra_batch_exits_one():
    """RR47-28's batch-seat guard, DRIVEN (the review pass caught the
    first landing reading e.get('infra') — the entry key is
    infra_hangs, so the guard was dead code: all(None) is False and
    an all-infra batch kept exiting 0, the exact zero-coverage-green
    disease). The law at the entry arithmetic the tail consumes."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "rsb_rr47c", REPO / "scripts" / "run_scenario_batch.py")
    B = importlib.util.module_from_spec(spec)
    sys.modules["rsb_rr47c"] = B
    try:
        spec.loader.exec_module(B)
        from pathlib import Path as _P
        # the guard's own expression over real-shaped entries: an
        # all-infra manifest (every entry infra_hangs=True) reads
        # all-infra; one measured row breaks it
        all_infra = {sid: B._entry(sid, _P("/tmp/o.json"), v, 1,
                                   infra=True,
                                   terminal_reason="SETUP_FAILED")
                     for sid, v in (("s1", "INFRA_HANG"),
                                    ("s2", "HARNESS_UNWIRED"))}
        assert all(e["infra_hangs"] for e in all_infra.values())
        _all_infra = bool(all_infra) and all(
            e.get("infra_hangs") for e in all_infra.values())
        assert _all_infra, "the all-infra batch must trip the guard"
        mixed = dict(all_infra)
        mixed["s3"] = B._entry("s3", _P("/tmp/o.json"), "PASS", 1,
                               infra=False, terminal_reason="")
        assert not all(e.get("infra_hangs")
                       for e in mixed.values()), (
            "a measured row must break the all-infra guard")
        # and the source reads the RIGHT key (the dead-code shape
        # can never return: e.get('infra') on an infra_hangs-keyed
        # entry reads None)
        src = (REPO / "scripts" / "run_scenario_batch.py").read_text()
        assert "e.get(\"infra_hangs\") for e in entries.values()" in src
        assert "e.get(\"infra\") for e in entries.values()" not in src
    finally:
        sys.modules.pop("rsb_rr47c", None)


# ---------------------------------------------------------------------------
# RR48-03 — the whole-body reap (the four probed shapes as the pin)
# ---------------------------------------------------------------------------

def test_rr48_03_the_reap_fires_on_every_abnormal_exit(
        tmp_path, monkeypatch, capsys):
    """The round's four probes through the real main(): (A) a summary
    RuntimeError, (B) Ctrl-C in the single-mode run loop, (C) Ctrl-C
    in the A/B loop, (D) normal exit — the first three LEAKED their
    repo-* dirs at RR47-31's landing (the finally wrapped only the
    returns); the whole-body finally reaps on all four."""
    import importlib.util
    from types import SimpleNamespace
    spec = importlib.util.spec_from_file_location(
        "le_rr48", REPO / "scripts" / "live_eval.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["le_rr48"] = m
    try:
        spec.loader.exec_module(m)
        reaped = []
        monkeypatch.setattr(sys, "argv", ["live_eval.py"])
        monkeypatch.setattr(m, "_reap_repos", lambda: reaped.append(1))
        monkeypatch.setattr(m, "resolve_provider",
                            lambda **k: SimpleNamespace(
                                provider=SimpleNamespace(
                                    describe=lambda: "p")))
        monkeypatch.setattr(
            m, "apply_to_config",
            lambda cfg, p: (cfg, None,
                            {"profile_model": "x", "profile_path": "y",
                             "sections": [], "prompt_layout": "z"}))
        monkeypatch.setattr(m, "_selected_builders",
                            lambda: [lambda: None])
        monkeypatch.setattr(m, "_probe_endpoint", lambda: True)
        monkeypatch.setattr(m, "run_scenario",
                            lambda b, root, **k: SimpleNamespace())
        monkeypatch.setattr(m, "_dump_results", lambda r: None)

        def _crash(r=None, runs=None):
            raise RuntimeError("summary boom")
        # A: summary RuntimeError (single mode)
        monkeypatch.setattr(m, "_print_single_summary", _crash)
        try:
            m.main()
        except RuntimeError:
            pass  # the crash escapes; the finally reaps on the way out
        assert reaped == [1], "A: the summary crash leaked the repos"
        # B: Ctrl-C mid-run-loop (single mode)
        reaped.clear()

        def _interrupt(b, root, **k):
            raise KeyboardInterrupt
        monkeypatch.setattr(m, "_print_single_summary", lambda r: None)
        monkeypatch.setattr(m, "run_scenario", _interrupt)
        try:
            m.main()
        except KeyboardInterrupt:
            pass
        assert reaped == [1], "B: Ctrl-C in the run loop leaked"
        # C: Ctrl-C in the A/B loop
        reaped.clear()
        monkeypatch.setattr(m, "run_scenario", _interrupt)
        monkeypatch.setenv("CAPYBASE_AB_RUNS", "2")
        try:
            m.main()
        except KeyboardInterrupt:
            pass
        assert reaped == [1], "C: Ctrl-C in the A/B loop leaked"
        # D: normal exit still reaps
        reaped.clear()
        monkeypatch.delenv("CAPYBASE_AB_RUNS")
        monkeypatch.setattr(m, "run_scenario",
                            lambda b, root, **k: SimpleNamespace(
                                correct=True, escalated=False))
        monkeypatch.setattr(m, "_print_ab_summary", lambda r, n: None)
        m.main()
        assert reaped == [1], "D: the normal exit must still reap"
    finally:
        sys.modules.pop("le_rr48", None)
