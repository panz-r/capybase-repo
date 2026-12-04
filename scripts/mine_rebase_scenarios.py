"""Multi-commit rebase scenario mining from real git history.

The companion to ``fetch_mergeconflict_datasets.py``: where that script mines
*single-file* 3-way merge conflicts, this one mines *multi-commit rebase
scenarios* — a source branch of N commits replayed onto a target, with conflicts
recorded at specific replay steps. This is the data shape that actually exercises
the history-aware mechanisms (conflict chains, future probes, branch intent):
single-file 3-way tuples have no replay sequence, so they can't.

How a scenario is mined (mirrors the production orchestrator's plan build +
the test ``multistep_builder``'s real-rebase drive, applied to a real clone):

1. Select a merge commit M with parents P1, P2 and merge-base O.
2. The SOURCE side = the longer of ``O..P1`` / ``O..P2`` (biases toward the
   feature branch); the TARGET = the other side. Skip if the source has fewer
   than ``require_min_commits`` (we want genuine multi-commit replays).
3. In a disposable linked worktree: check out the target tip, branch off, and
   ``git rebase <source_tip>`` — replaying the source commits onto the target.
4. At each rebase stop, if paths are unmerged, record a :class:`ConflictStep`
   (step index, paths, 3-way stage blobs, marker-regenerated text). Resolve by
   taking the source side verbatim and ``--continue`` to advance.
5. Emit a :class:`RebaseScenario` carrying the full source-commit sequence (via
   ``replayed_commit_sequence``, the same call the orchestrator makes) + the
   conflict steps. The output JSON is ``RebasePlan``-compatible.

The clones live in ``external-datasets/`` (blob-filtered, gitignored); scenarios
are written to ``extracted-testdata/rebase-scenarios/`` (gitignored,
clean-skip-when-empty, same contract as the realworld cases).

CLI: ``python scripts/mine_rebase_scenarios.py --dataset {id|all}
--max-scenarios N --language {rust|python|c|cpp|php|all} (RR51-12)``.
"""

from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import tempfile
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterator

# Reuse the dataset registry + clone helper + path constants from the sibling
# fetch script so this stays the single source of truth for where clones live.
# (scripts/ is a package — see scripts/__init__.py — so this import works both
# when run as `python scripts/mine_...` from the repo root and via -m.)
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))
from scripts.fetch_mergeconflict_datasets import (  # noqa: E402
    DATASETS,
    EXTERNAL,
    REPO_ROOT,
    TESTDATA,
    Dataset,
    clone_repo,
)

_log = logging.getLogger("capybase.mine_rebase_scenarios")


class _HardMineError(RuntimeError):
    """RR47-04: the clone-level failure class (a rebase dying outside
    rc∈{0,1} — the blob:none lazy-fetch death; a present index stage
    unreadable). Distinct from a merge's soft unsuitability (None): a
    hard error means the OBJECT STORE could not serve the mining, so
    every subsequent merge would fail the same way — the per-merge
    ``except`` re-raises it (one dead clone must read as a FAILED run:
    no clear, a non-zero exit — never a silent "zero scenarios" that
    RR46-44's success-with-zero-clears law would then bless)."""


def _proc_rc(repo: Path, *args: str) -> int:
    """Run git, return its rc (no raise — the caller classifies)."""
    return _git_proc(repo, *args).returncode

#: Output dir for mined rebase scenarios (gitignored, clean-skip-when-empty).
SCENARIO_DIR = REPO_ROOT / "extracted-testdata" / "rebase-scenarios"

#: Only consider merge commits whose replayed side has this many commits.
#: Lower = more scenarios but noisier (1-commit branches aren't "multi-commit").
#: For C runs, pass --min-commits 1 to admit single-commit PR rebases (C projects
#: often merge single-commit feature branches).
DEFAULT_MIN_COMMITS = 2
#: Cap scenarios per repo (each drives a real rebase in a worktree — expensive).
#: NOTE: the cap counts ALL yielded scenarios BEFORE the language filter, so
#: mixed-language repos under-harvest the target language. For C runs on
#: mixed-language repos (e.g. sqlite, which has Python test harness), pass
#: --max-scenarios 100+ to leave headroom for the filter to drop non-C scenarios.
DEFAULT_MAX_SCENARIOS = 40


# ---------------------------------------------------------------------------
# data model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConflictStep:
    """One conflicted replay step, with the 3-way blobs captured from the index.

    ``step`` is 1-based (the Nth replayed commit). ``path`` is the repo-relative
    file. The ``base``/``current``/``replayed`` blobs are the stage-1/2/3 index
    entries (base=merge-base, current=target-side, replayed=source-side), decoded
    as text. ``replayed_commit_oid`` is the commit being replayed at this step
    (so history features can derive future touches). ``marker_text`` is the
    conflict-marker-regenerated file content at this step.
    """

    step: int
    path: str
    replayed_commit_oid: str
    base: str
    current: str
    replayed: str
    marker_text: str


@dataclass(frozen=True)
class RebaseScenario:
    """A mined multi-commit rebase scenario."""

    id: str
    dataset: str
    source_tip_oid: str
    target_tip_oid: str
    merge_base_oid: str
    #: The replayed source-commit sequence (ReplayCommit-shaped dicts, oldest-
    #: first). Matches the persisted ``rebase_plan.json`` schema exactly.
    source_commits: list[dict]
    conflict_steps: list[ConflictStep]
    license: str
    source_url: str
    clone_subdir: str
    #: The human merge commit this scenario was mined from — the ORACLE:
    #: its tree is the ground truth for per-file verdicts (the merged
    #: content of each conflicted file).
    merge_oid: str = ""
    #: 0 = the source range has no inner merges (linear replay
    #: reproduces every resolution); >0 flags information loss.
    inner_merges_in_source: int = 0

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


# ---------------------------------------------------------------------------
# git helpers (subprocess-based; the clone is a real repo, not a GitBackend)
# ---------------------------------------------------------------------------


def _git_env() -> dict:
    """s27-84: hermetic + locale-stable git env — a global
    rebase.backend=apply made _rebase_in_progress read every stop as
    done (all scenarios dropped as "clean rebase"); gpgsign broke every
    --continue silently. Same isolation as the test shims.

    2026-11-19 (the cap-40 re-mine's blocker): the hermetic global
    config also nulls the user's commiter identity — and a rebase
    that RECREATES commits needs one, so every conflicted replay
    died rc=128 at its first pick ("Please tell me who you are",
    misread upstream as a lazy-fetch death; only fast-forward-clean
    merges survived). The synthetic identity rides ENV (config-level
    isolation intact — no rebase.backend/gpgsign leakage, none of
    the user's identity in the throwaway worktrees' recreated
    commits)."""
    import os
    env = dict(os.environ)
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["LC_ALL"] = "C"
    env["GIT_PAGER"] = "cat"
    env["GIT_AUTHOR_NAME"] = "capybase scenario miner"
    env["GIT_AUTHOR_EMAIL"] = "miner@capybase.invalid"
    env["GIT_COMMITTER_NAME"] = "capybase scenario miner"
    env["GIT_COMMITTER_EMAIL"] = "miner@capybase.invalid"
    return env


def _git_proc(repo: Path, *args: str, input_bytes: bytes | None = None):
    """RR46-47: the raw proc with the production trio (DEVNULL stdin —
    a credential prompt must never hang the miner; replace-decode is
    the callers' business; a timeout — git must not hang forever)."""
    import subprocess
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        input=input_bytes,
        stdin=subprocess.DEVNULL if input_bytes is None else None,
        timeout=300,
        env=_git_env(),
    )


def _git(repo: Path, *args: str, check: bool = True, input_bytes: bytes | None = None) -> str:
    """Run git in ``repo``; return stdout. Raise on failure when check=True."""
    proc = _git_proc(repo, *args, input_bytes=input_bytes)
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"git {args[0]} failed (rc={proc.returncode}): "
            f"{proc.stderr.decode('utf-8', errors='replace').strip()}"
        )
    return proc.stdout.decode("utf-8", errors="replace")


def _git_raw(repo: Path, *args: str, check: bool = True) -> bytes:
    import subprocess

    proc = subprocess.run(["git", "-C", str(repo), *args],
                          capture_output=True, env=_git_env())
    if check and proc.returncode != 0:
        raise RuntimeError(
            f"git {args[0]} failed (rc={proc.returncode}): "
            f"{proc.stderr.decode('utf-8', errors='replace').strip()}"
        )
    return proc.stdout


def _merge_commits(repo: Path, *, limit: int) -> list[str]:
    """Recent 2-parent merge commit OIDs (newest-first), capped at ``limit``."""
    # RR46-38 (RF-929): fail-CLOSED — the fetch twin's RR42-11 fix. A
    # failed rev-list (a broken clone) used to fold to `[]`, read as
    # zero merges, and the clear-first writer DELETED the dataset's
    # prior scenarios before exiting 0 (probed: written scenario
    # destroyed, exit 0).
    out = _git(
        repo, "rev-list", "--merges", "--min-parents=2", f"--max-count={limit}",
        "--format=%H", "HEAD",
    )
    # rev-list --format prepends "commit <oid>"; extract the bare OIDs.
    oids = []
    for line in out.splitlines():
        line = line.strip()
        if line.startswith("commit "):
            oids.append(line[len("commit "):])
    return oids


def _parents(repo: Path, oid: str) -> list[str]:
    out = _git(repo, "rev-list", "--parents", "--max-count=1", oid).strip()
    parts = out.split()
    return parts[1:]  # parts[0] is the commit itself


def _merge_base(repo: Path, a: str, b: str) -> str | None:
    # RR46-38: rc!=1 failures used to fold to "" -> None (indistinguishable
    # from no-merge-base). rc 1 IS "no merge base" (git's contract); anything
    # else raises.
    proc = _git_proc(repo, "merge-base", a, b)
    if proc.returncode == 1:
        return None
    if proc.returncode != 0:
        raise RuntimeError(
            f"merge-base failed (rc {proc.returncode}): "
            f"{(proc.stderr or '').decode(errors='replace')[:120]}")
    return proc.stdout.decode(errors="replace").strip() or None


def _commit_count(repo: Path, base: str, tip: str) -> int:
    """Number of commits in ``base..tip`` (the replayed side's length)."""
    # RR46-38: fail-closed (a broken clone folded to "" -> 0)
    out = _git(repo, "rev-list", "--count", f"{base}..{tip}").strip()
    try:
        return int(out)
    except ValueError:
        return 0


def _build_markers(base: str, current: str, replayed: str) -> str | None:
    """Regenerate authentic conflict markers via ``git merge-file``.

    Returns the marker-marked text, or None if the merge is clean (no conflict).
    Mirrors ``fetch_mergeconflict_datasets.build_markers`` but operates on text
    we already have (the mining worktree holds the 3-way blobs in its index).

    RR42-13's law at this twin (the RR42 review): merge-file runs on RELATIVE
    names under the hermetic env — absolute paths made the marker labels the
    temp dir's (``<<<<<<< /tmp/tmpab12/A``), run-dependent bytes in every
    mined step — and only git's documented window reads as a conflict (1-127,
    the conflict count); any other exit raises (the per-merge barrier names
    it), never an empty "conflict" step.
    """
    from capybase.process_hygiene import scratch_dir
    with tempfile.TemporaryDirectory(dir=scratch_dir()) as td:
        d = Path(td)
        (d / "O").write_text(base)
        (d / "A").write_text(current)   # "ours" = target side
        (d / "B").write_text(replayed)  # "theirs" = source side
        # git merge-file A O B: merges B into A using base O; writes markers to A.
        import subprocess
        proc = subprocess.run(
            ["git", "-C", str(d), "merge-file", "-p", "--diff3", "A", "O", "B"],
            capture_output=True, env=_git_env(),
        )
        if proc.returncode == 0:
            return None
        if not 1 <= proc.returncode <= 127:
            raise RuntimeError(
                f"git merge-file failed (rc={proc.returncode}): "
                f"{proc.stderr.decode('utf-8', errors='replace').strip()[:160]}"
            )
        return proc.stdout.decode("utf-8", errors="replace")


def _unmerged_paths(repo: Path) -> list[str]:
    """Distinct unmerged paths in the worktree, sorted."""
    out = _git_raw(repo, "ls-files", "-u", "-z")
    paths: set[str] = set()
    for record in out.split(b"\0"):
        if not record.strip():
            continue
        # "<mode> <oid> <stage>\t<path>"
        meta, _, path = record.partition(b"\t")
        if path:
            paths.add(path.decode("utf-8", errors="replace"))
    return sorted(paths)


def _stage_blob(repo: Path, path: str, stage: int) -> str:
    """The decoded text of ``path`` at unmerged ``stage`` (1=base,2=target,3=source).

    RR47-04 (the fabricated-empty-base fold): this used to read with
    ``check=False`` — a PRESENT stage failing to read (a blob:none
    clone's lazy fetch dying mid-``show``) folded to b"" and the
    marker was built from a LIE about the base, minting a corrupt
    scenario silently. Stage PRESENCE is decided by ``ls-files -u``
    (an absent stage — the added-by-both no-base class — is the
    honest empty string); a present-but-unreadable stage RAISES."""
    listing = _git_raw(repo, "ls-files", "-u", "--", path,
                       check=True).decode("utf-8", errors="replace")
    stage_present = any(
        len(line.split("\t")[0].split()) >= 3
        and line.split("\t")[0].split()[2] == str(stage)
        for line in listing.splitlines() if line.strip())
    if not stage_present:
        return ""
    return _git_raw(repo, "show", f":{stage}:{path}",
                    check=True).decode("utf-8", errors="replace")


# ---------------------------------------------------------------------------
# the mining core
# ---------------------------------------------------------------------------


def mine_rebase_scenarios(
    clone: Path,
    *,
    merge_limit: int = 200,
    max_scenarios: int = DEFAULT_MAX_SCENARIOS,
    require_min_commits: int = DEFAULT_MIN_COMMITS,
    require_linear: bool = False,
) -> Iterator[RebaseScenario]:
    """Yield multi-commit rebase scenarios mined from ``clone``.

    For each candidate merge commit, derives a source/target pair, drives a real
    rebase in a disposable worktree, and records the conflicted steps. Skips
    merges that don't yield a multi-commit replay or produce no conflicts. Stops
    after ``max_scenarios`` valid scenarios. Never raises on a single bad merge
    (logs + continues); a failed worktree is always cleaned up.
    """
    from capybase.git_backend import GitBackend

    gb = GitBackend(clone)
    merges = _merge_commits(clone, limit=merge_limit)
    _log.info("mining %s: %d candidate merges", clone.name, len(merges))

    found = 0
    for m in merges:
        if found >= max_scenarios:
            break
        try:
            scenario = _mine_one_merge(gb, clone, m, require_min_commits,
                                       require_linear=require_linear)
            if scenario is not None:
                yield scenario
                found += 1
        except _HardMineError:
            # RR47-04: the clone could not serve the mining (lazy-fetch
            # death, unreadable stage) — re-raise: this is NOT a
            # per-merge unsuitability, the run FAILED and must not
            # clear the dataset's prior scenarios on its way out.
            raise
        except Exception as exc:  # noqa: BLE001 - one bad merge must not stop the run
            # TWICE-LEARNED (shutil import; .stdout-on-str): a bug in
            # _mine_one_merge surfaces as a silent per-merge "skipped" and
            # reads as "this repo has no scenarios". WARN with the exception
            # type so the log distinguishes bugs (AttributeError etc.) from
            # legitimate unsuitability (returned None above).
            _log.warning("merge %s FAILED (not skipped — likely a bug): %s: %s",
                         m[:8], type(exc).__name__, exc)


def _mine_one_merge(
    gb: GitBackend, clone: Path, merge_oid: str, require_min_commits: int,
    *, require_linear: bool = False,
) -> RebaseScenario | None:
    """Mine one merge commit into a scenario, or None if it's unsuitable."""
    parents = _parents(clone, merge_oid)
    if len(parents) < 2:
        return None
    p1, p2 = parents[0], parents[1]
    base = _merge_base(clone, p1, p2)
    if base is None:
        return None
    # The source = the longer side; target = the other. Biases toward the
    # feature branch (more commits to replay).
    n1 = _commit_count(clone, base, p1)
    n2 = _commit_count(clone, base, p2)
    if n1 >= n2:
        source_tip, target_tip, source_n = p1, p2, n1
    else:
        source_tip, target_tip, source_n = p2, p1, n2
    if source_n < require_min_commits:
        return None
    inner_merges = int(_git(clone, "rev-list", "--merges", "--count",
                            f"{base}..{source_tip}").strip() or 0)
    if require_linear and inner_merges > 0:
        _log.debug("merge %s skipped: source range has %d inner merge(s) "
                   "(linear replay drops their resolutions)",
                   merge_oid[:8], inner_merges)
        return None

    # Drive the rebase in a throwaway worktree.
    wt_path: Path | None = None
    replay_branch = f"capybase-mine-{uuid.uuid4().hex[:8]}"
    try:
        from capybase.process_hygiene import scratch_dir
        wt_path = Path(tempfile.mkdtemp(dir=scratch_dir(), prefix="capybase-mine-"))
        res = gb.add_worktree(wt_path, detach=True)
        if not res.ok:
            return None
        # Check out the target tip + branch off, then rebase the source onto it.
        _git(wt_path, "checkout", "-q", "-b", replay_branch, target_tip)
        # Capture the source-commit sequence BEFORE the rebase (stable OIDs).
        source_commits = gb.replayed_commit_sequence(base, source_tip)
        # Drive the rebase: replay source_tip onto the target branch.
        # RR47-04 (the vanished-scenario fold): rc 0 = clean replay
        # (no scenario, legit); rc 1 = conflict stop (the mining
        # path); ANY OTHER rc is a git-level failure (a blob:none
        # lazy-fetch death, usage/internal error) — the old
        # ``check=False`` let it fall through to an empty conflict
        # capture and the merge folded to "no scenario", vanishing
        # silently. Fail-closed with the rc named.
        _rb_rc = _proc_rc(wt_path, "rebase", "--onto", target_tip,
                          base, source_tip)
        if _rb_rc not in (0, 1):
            raise _HardMineError(
                f"rebase --onto failed rc={_rb_rc} (lazy-fetch or "
                f"internal failure) — the scenario cannot be mined "
                f"honestly")

        conflict_steps = _capture_conflict_steps(wt_path, source_commits)
        if not conflict_steps:
            return None  # clean rebase — no history-aware scenario

        return RebaseScenario(
            id="",  # filled by the writer (dataset + index)
            dataset="",  # filled by the writer
            source_tip_oid=source_tip,
            target_tip_oid=target_tip,
            merge_base_oid=base,
            merge_oid=merge_oid,
            inner_merges_in_source=inner_merges,
            source_commits=source_commits,
            conflict_steps=conflict_steps,
            license="",  # filled by the writer
            source_url="",  # filled by the writer
            clone_subdir="",  # filled by the writer
        )
    finally:
        if wt_path is not None and wt_path.exists():
            try:
                gb.remove_worktree(wt_path, force=True)
            except Exception:  # noqa: BLE001
                pass
            try:
                gb.prune_worktrees()
            except Exception:  # noqa: BLE001
                pass  # s27-67: a prune failure must not abort a mined result
            # s27-84: the replay branch leaked per candidate merge (up to
            # merge_limit refs accumulating in the shared clone).
            try:
                _git(clone, "branch", "-D", replay_branch, check=False)
            except Exception:  # noqa: BLE001
                pass
            shutil.rmtree(wt_path, ignore_errors=True)


def _capture_conflict_steps(wt: Path, source_commits: list[dict]) -> list[ConflictStep]:
    """Walk a stopped rebase, recording each conflicted step until it completes.

    Resolves each conflict by taking the source side verbatim (we control the
    replay; the source-side content is the "intended" replay) and continues.
    Returns the captured steps (1-based). Mirrors ``multistep_builder``'s loop.
    """
    steps: list[ConflictStep] = []
    step_index = 0
    # Guard against infinite loops: never more iterations than source commits + a
    # small margin (a rebase can't stop more often than it has commits to replay).
    max_iters = len(source_commits) + 2 if source_commits else 50
    for _ in range(max_iters):
        unmerged = _unmerged_paths(wt)
        if not unmerged:
            # No conflict here. Is the rebase done?
            if not _rebase_in_progress(wt):
                break
            # Mid-clean-replay: nudge continue and advance.
            _git(wt, "rebase", "--continue", check=False)
            step_index += 1
            continue
        # Conflicted step: record each path's 3-way blobs.
        step_index += 1
        # RR41-27: attribute the replayed commit by REPLAY POSITION, not
        # stop count — git only stops on conflicts/empty-pauses, so any
        # cleanly-replayed commit consumed no iteration and the old
        # `source_commits[step_index - 1]` correspondence broke at the
        # FIRST clean commit (a 2-commit branch with c1 clean recorded
        # c1's oid for c2's conflict). REBASE_HEAD is the commit being
        # replayed AT this stop; the stop-count form stays only as the
        # honest degradation when a git version sets neither.
        _head = _git(wt, "rev-parse", "REBASE_HEAD",
                     check=False).strip()
        _known = {c["oid"] for c in source_commits}
        replayed_oid = _head if _head in _known else (
            source_commits[step_index - 1]["oid"]
            if step_index - 1 < len(source_commits)
            else ""
        )
        for path in unmerged:
            base_b = _stage_blob(wt, path, 1)
            cur_b = _stage_blob(wt, path, 2)
            rep_b = _stage_blob(wt, path, 3)
            marker = _build_markers(base_b, cur_b, rep_b)
            if marker is None:
                continue  # somehow clean despite unmerged — skip
            steps.append(ConflictStep(
                step=step_index, path=path,
                replayed_commit_oid=replayed_oid,
                base=base_b, current=cur_b, replayed=rep_b,
                marker_text=marker,
            ))
        # Resolve by taking the source (stage 3) side verbatim, then continue.
        for path in unmerged:
            _git_raw(wt, "checkout", "--theirs", "--", path, check=False)
            _git(wt, "add", "--", path)
        _git(wt, "rebase", "--continue", check=False)
    return steps


def _rebase_in_progress(wt: Path) -> bool:
    res = _git(wt, "rev-parse", "--git-path", "rebase-merge", check=False).strip()
    return bool(res) and (wt / res).is_dir()


# ---------------------------------------------------------------------------
# writing
# ---------------------------------------------------------------------------


def process(
    dataset: Dataset,
    *,
    max_scenarios: int = DEFAULT_MAX_SCENARIOS,
    require_min_commits: int = DEFAULT_MIN_COMMITS,
    language: str = "rust",
    require_linear: bool = False,
) -> int:
    """Mine scenarios for ``dataset`` and write them to SCENARIO_DIR.

    The prior scenario set clears only AFTER the full replacement set
    is written to .tmp files (RR49-04's swap-back — a crash in mining
    or the write phase leaves the priors intact). Returns the number
    written. Filters by ``language`` against the conflict files'
    extension (rust=.rs, python=.py) — pass ``"all"`` to keep every
    language.
    """
    clone = EXTERNAL / dataset.extract_subdir
    if not (clone / ".git").exists():
        _log.warning("[skip] %s: clone not present at %s", dataset.id, clone)
        return 0
    SCENARIO_DIR.mkdir(parents=True, exist_ok=True)
    # RR46-40: the writer is ATOMIC per scenario (tmp + rename — one
    # torn file used to crash every future batch at select_scenarios
    # while the corpus loader silently skipped the same file)
    import os as _os
    # RR47-04 (RF-935, the clear-after-full-success law): the clear
    # used to run BEFORE the mining loop — but mine_rebase_scenarios
    # is a GENERATOR, so the raise landed on the first next(), AFTER
    # the unlink: a broken/unfetched clone destroyed the dataset's
    # prior scenarios and then died (probed by the round: "PRIOR
    # SCENARIO DESTROYED: True"; RR46-38's in-code comment asserted
    # the probed-false opposite — "a failure path never reaches
    # here"). The generator is MATERIALIZED first: every raise path
    # (the rev-list leg, the hard-clone class) lands before any
    # unlink; only a fully-yielded mining run may clear.
    mined = list(mine_rebase_scenarios(
        clone,
        max_scenarios=max_scenarios,
        require_min_commits=require_min_commits,
        require_linear=require_linear,
    ))
    # RR49-04: the old pre-phase clear ran HERE — a write-phase crash
    # (the whole mining+write span) destroyed the prior dataset; the
    # clear moved to the swap-back seat after the full tmp set lands

    # RR46-46: the extension map matches the LOADER's language
    # classification — "c" includes .h (header-only conflict scenarios
    # count as c downstream; the old .c-only map silently dropped
    # them), and php is a real mapping (the old None mined ALL
    # languages under --language php)
    _EXTS = {"rust": (".rs",), "python": (".py",), "c": (".c", ".h"),
             # RR47-27: .hh joins the loader's own cpp set
             # (rebase_scenario_loader counts .hh as cpp — the gap
             # silently dropped header-only scenarios)
             "cpp": (".cpp", ".cc", ".cxx", ".hpp", ".hh"),
             "php": (".php",)}
    ext = _EXTS.get(language)
    written = 0
    # RR49-04 (the swap-back, RF-935's completion): sweep LAST run's
    # stale .tmp litter first (before this run's tmps exist), then
    # write the FULL temp set, and only then clear the prior .json
    # set — the clear-to-replace window shrinks from the whole
    # mining+write span to a handful of renames, so a write-phase
    # crash (a slow mining run's Ctrl-C is realistic) leaves the
    # PRIOR dataset intact beside the tmp set
    for old in SCENARIO_DIR.glob(f"{dataset.id}-*.json.tmp"):
        old.unlink()
    _pending: list = []
    for scenario in mined:
        # Language filter on the conflict paths.
        if ext is not None and not any(s.path.endswith(ext) for s in scenario.conflict_steps):
            continue
        scenario_id = f"{dataset.id}-rebase-{written + 1:04d}"
        full = RebaseScenario(
            id=scenario_id, dataset=dataset.id,
            source_tip_oid=scenario.source_tip_oid,
            target_tip_oid=scenario.target_tip_oid,
            merge_base_oid=scenario.merge_base_oid,
            source_commits=scenario.source_commits,
            conflict_steps=scenario.conflict_steps,
            license=dataset.license, source_url=dataset.source_url,
            clone_subdir=dataset.extract_subdir,
            merge_oid=scenario.merge_oid,
            inner_merges_in_source=scenario.inner_merges_in_source,
        )
        # RR48-13 + RR49-04: the write is TWO-PHASE with a LATE clear —
        # every tmp lands first, then the prior .json set clears, then
        # every replace runs. A crash before the clear (mining, write)
        # leaves the PRIOR dataset intact beside the tmp set; the
        # replace window itself is a handful of atomic renames.
        out = SCENARIO_DIR / f"{scenario_id}.json"
        _tmp = out.with_suffix(".json.tmp")
        _tmp.write_text(json.dumps(full.to_dict(), ensure_ascii=False, indent=2))
        _pending.append((scenario_id, _tmp, out,
                         len(full.source_commits),
                         len(full.conflict_steps)))
        written += 1
    # the swap-back seat: the prior set clears ONLY now — the full
    # temp set exists on disk (a raise above reached here with the
    # priors untouched). A SUCCESSFUL zero-yield run still clears
    # (RR46-44's law — the destruction fix must not over-correct into
    # never-clearing; an empty mine is the dataset's new truth)
    for old in SCENARIO_DIR.glob(f"{dataset.id}-*.json"):
        old.unlink()
    for scenario_id, _tmp, out, n_commits, n_steps in _pending:
        _os.replace(_tmp, out)   # RR46-40: atomic — no torn scenario JSON
        _log.info("[wrote] %s (%d commits, %d conflict steps)",
                  scenario_id, n_commits, n_steps)
    _log.info("mined %s: %d scenarios", dataset.id, written)
    return written


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dataset", default="all", choices=["all", *DATASETS],
                   help="dataset id to mine (default: all git-history datasets)")
    p.add_argument("--max-scenarios", type=int, default=DEFAULT_MAX_SCENARIOS,
                   help=f"cap scenarios per repo (default {DEFAULT_MAX_SCENARIOS})")
    p.add_argument("--require-linear", action="store_true",
                    help="only mine scenarios whose source range has NO inner "
                         "merge commits — linear replay drops inner-merge "
                         "resolutions, making such oracles unreproducible "
                         "(the tikv-0001 class)")
    p.add_argument("--min-commits", type=int, default=DEFAULT_MIN_COMMITS,
                   help=f"min source-side commits to keep a scenario (default {DEFAULT_MIN_COMMITS})")
    p.add_argument("--language", default="rust",
                   choices=["rust", "python", "c", "cpp", "php", "all"],
                   help="filter scenarios by conflict-file language (default rust). "
                        "php: the cap-40 re-mine's find — RR47-27 fixed the "
                        "unmapped-value class in the FETCH script's twin gate; "
                        "this one never got it, and guzzle/symfony died rc=2 "
                        "(argparse) while _EXTS carried the real php mapping "
                        "the whole time.")
    p.add_argument("--list", action="store_true", help="list registered datasets and exit")
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )
    if args.list:
        for did, ds in DATASETS.items():
            if ds.kind == "git-history":
                print(f"{did:24} {ds.extract_subdir:14} {ds.url}")
        return 0

    ids = [args.dataset] if args.dataset != "all" else [
        did for did, ds in DATASETS.items() if ds.kind == "git-history"
    ]
    total = 0
    for did in ids:
        ds = DATASETS[did]
        # Ensure the clone exists (blob-filtered, idempotent).
        clone_repo(ds)
        n = process(ds, max_scenarios=args.max_scenarios,
                    require_min_commits=args.min_commits, language=args.language,
                    require_linear=args.require_linear)
        total += n
    print(f"mined {total} scenario(s) into {SCENARIO_DIR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
