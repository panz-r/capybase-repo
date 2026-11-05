"""M8 / RP10 (S29-313b, M8-J): the GIT-CLEAN DIFFERENTIAL ORACLE —
for a case where normal Git replays CLEANLY, construct the
planner's plan in shadow and INSIST ON TREE-OID EQUALITY. Equality
is a free correctness example (the planner would have produced
git's own tree — the harvest's clean-replay set is thousands of
them); inequality is a measured mismatch with the diff naming
what diverged. The corpus is the harvest's own clean-replay set,
and the aggregated rate is RP13's plan-correctness metric — the
number RP15's Tier-A gate reads.

ONE SCRATCH, BOTH SIDES, ALWAYS DISCARDED (the S29-200 machinery,
dryrun's import precedent, RP9's teardown pattern): a base commit
is minted from the target tree, NORMAL git cherry-pick produces
the ground-truth tree, the scratch resets and the plan's
operations are applied (plan_simulate's applier — the original-
coordinates structural checks are the plan side's own gates) and
written to a second tree. Both trees live in the scratch's ODB,
are compared BY OID (content addressing makes the comparison
independent of which side wrote first), diffed for the mismatch
reasons while both exist, and die with the teardown — the user's
ODB gains nothing.

THE VERDICT TRI-STATE: CORRECT (clean replay, oids equal);
MISMATCH (clean replay, oids differ — or the plan side failed to
construct at all, honestly a mismatch with the structural
reasons); NOT_CLEAN (git itself conflicted — the oracle DOES NOT
JUDGE; the conflict path belongs to the rescue (RP12), and a
not-clean case never enters the correctness denominator).

CONFLICT RESCUE ONLY WHEN A FULLY VERIFIED PLAN EXISTS (RP12's
law, restated here because this module defines what the rescue
would be measured against); Tier-A bypass is RP15's GATED
decision, never a milestone.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from capybase.candidate_ref import (
    _create_session_odb,
    _delete_anchors,
)
from capybase.git_backend import GitBackend
from capybase.plan_simulate import _apply_operations
from capybase.replay_plan import ReplayPlan
from capybase.session import new_session_id


class OracleVerdict(Enum):
    CORRECT = "correct"            # clean replay, tree oids equal
    MISMATCH = "mismatch"          # clean replay, trees differ
    NOT_CLEAN = "not_clean"        # git itself conflicted — no
    # verdict; the rescue's territory (RP12), never the
    # correctness denominator


@dataclass(frozen=True)
class OracleResult:
    """One case's differential measurement. ``case`` is the
    caller's identity string (the journal carries it); the trees
    are RECORDS — their objects died with the teardown."""

    case: str
    verdict: OracleVerdict
    git_tree: str = ""
    plan_tree: str = ""
    mismatch: tuple[str, ...] = ()
    main_head_after: str = ""

    def to_event_payload(self) -> dict:
        """The plan_correctness journal event's payload (the RP13
        projection's input; RP15's gate reads the aggregate)."""
        return {"case": self.case,
                "verdict": self.verdict.value,
                "git_clean": self.verdict is not
                OracleVerdict.NOT_CLEAN,
                "tree_oid_equal": self.verdict is
                OracleVerdict.CORRECT,
                "git_tree": self.git_tree,
                "plan_tree": self.plan_tree,
                "mismatch": list(self.mismatch)}


@dataclass(frozen=True)
class OracleSummary:
    """The aggregate over a corpus of results — RP13's
    plan-correctness metric. NOT_CLEAN cases are EXCLUDED from
    the denominator (the oracle judges clean-Git cases only)."""

    total: int = 0
    correct: int = 0
    mismatch: int = 0
    not_clean: int = 0

    @property
    def judged(self) -> int:
        return self.correct + self.mismatch

    @property
    def correctness_rate(self) -> "float | None":
        """None when nothing was judged — an empty corpus has no
        rate, and RP15's 'essentially perfect' bar never reads a
        vacuous 1.0."""
        if not self.judged:
            return None
        return self.correct / self.judged


def summarize_oracle(results) -> OracleSummary:
    items = list(results)      # tally and total over ONE pass —
    # a generator consumed by the loop must not yield total=0
    tallies = {"correct": 0, "mismatch": 0, "not_clean": 0}
    for r in items:
        tallies[r.verdict.value] = \
            tallies.get(r.verdict.value, 0) + 1
    return OracleSummary(total=len(items),
                         correct=tallies["correct"],
                         mismatch=tallies["mismatch"],
                         not_clean=tallies["not_clean"])


def run_differential_oracle(plan: ReplayPlan, git: GitBackend, *,
                            source_oid: str, target_oid: str,
                            case: str = "") -> OracleResult:
    """Measure one case. The teardown ALWAYS runs — every outcome,
    raised exceptions included, leaves the user's repo
    byte-identical (the objects die with the scratch; a discard is
    a plain rm). Caller bugs (empty inputs) raise ValueError and
    an input/object error during the replay raises RuntimeError —
    never a fabricated verdict about a replay that did not run."""
    session = new_session_id()
    scratch_git: GitBackend | None = None
    scratch_repo: Path | None = None
    head_before = git.head_oid()

    def _done(verdict, git_tree="", plan_tree="", mismatch=()) \
            -> OracleResult:
        # RR-N-26: the parenthesized single-argument call form
        # ``mismatch=("msg")`` passes a plain str, not a tuple —
        # tuple(str) explodes it into single-character elements,
        # turning the reason into character soup exactly on the
        # infra-failure paths it exists to explain. A string wraps
        # as ONE element; lists/tuples/generators tupled as before.
        if isinstance(mismatch, str):
            mismatch = (mismatch,)
        return OracleResult(case, verdict, git_tree, plan_tree,
                            tuple(mismatch), git.head_oid())

    try:
        if not plan.target_tree or not source_oid or not target_oid:
            # a caller bug, never a verdict — an oracle result
            # claims a replay ran, and none did
            raise ValueError(
                "oracle inputs missing (source_oid, target_oid, "
                "plan.target_tree)")
        scratch_git, scratch_repo = _create_session_odb(
            git, session, source_oid, target_oid)

        def _run(*args, **kw):
            return scratch_git._run(list(args), **kw)

        # the oracle MINTS commits (base + cherry-pick): the fresh
        # scratch has no identity of its own — copy the main
        # repo's, fall back to a fixed one, best-effort
        for key in ("user.name", "user.email"):
            val = git._run(["config", key],
                           what="oracle: read identity")
            _run("config", key,
                 val.stdout.strip() if val.ok and val.stdout.strip()
                 else f"capybase-oracle-{key.split('.')[1]}")

        # -- the base commit: the target tree as a commit the
        #    scratch can check out --
        base = _run("commit-tree", plan.target_tree, "-m",
                    "oracle base")
        if not base.ok:
            return _done(OracleVerdict.MISMATCH,
                         mismatch=("the base commit did not mint: "
                                   + base.stderr.strip()[:120]))
        r = _run("reset", "--hard", base.stdout.strip())
        if not r.ok:
            return _done(OracleVerdict.MISMATCH,
                         mismatch=("the scratch did not reset onto "
                                   "the target: "
                                   + r.stderr.strip()[:120]))

        # -- git's side: NORMAL cherry-pick, the ground truth --
        pick = _run("cherry-pick", source_oid)
        if not pick.ok:
            # DISAMBIGUATE the failure: a CONFLICT in progress
            # (CHERRY_PICK_HEAD exists) is the honest NOT_CLEAN —
            # anything else (a bad oid, a missing object) is an
            # infra error that must NOT silently vanish into the
            # not_clean bucket and out of the metric's denominator
            in_progress = _run("rev-parse", "-q", "--verify",
                               "CHERRY_PICK_HEAD")
            err_msg = (pick.stderr or pick.stdout).strip()
            if in_progress.ok:
                _run("cherry-pick", "--abort")
                return _done(OracleVerdict.NOT_CLEAN)
            # RR18-39: git itself has NO ground truth for some
            # legitimate picks — an empty/pre-applied change ("is
            # now empty" / "nothing to commit") or a merge commit
            # without -m. These declined WITHOUT a sequencer state
            # and crashed the whole evaluation batch as
            # RuntimeError; they are honest not-judged cases.
            if any(sig in err_msg for sig in (
                    "is now empty", "nothing to commit",
                    "is a merge but no -m option")):
                _run("cherry-pick", "--abort")  # best-effort
                _run("reset", "--hard", base.stdout.strip())
                return _done(OracleVerdict.NOT_CLEAN,
                             mismatch=("git declined the pick: "
                                       + err_msg[:120],))
            raise RuntimeError(
                "cherry-pick failed without a conflict (input or "
                "object error): "
                + err_msg[:200])
        # RR29-73: the two verdict-feeding git reads are .ok-checked
        # and raise per the module's own law (infra errors "must NOT
        # silently vanish … raise RuntimeError — never a fabricated
        # verdict"); a failed rev-parse yielded "" and the OID
        # comparison fabricated MISMATCH with an empty ground truth.
        _rp = _run("rev-parse", "HEAD^{tree}")
        if not _rp.ok:
            raise RuntimeError(
                "rev-parse of the source tree failed: "
                + _rp.stderr.strip()[:200])
        git_tree = _rp.stdout.strip()
        # RR29-73: created-file EOL and MODE derive from the SOURCE
        # commit's blob (HEAD here — post-pick, pre-reset): eol
        # defaulted True (forcing a trailing newline on a NOEOL
        # creation) and write_text always produced a regular 100644
        # file, so byte-perfect NOEOL/executable/symlink creations
        # were permanently MISMATCH — poisoning the correctness rate
        # RP15's Tier-A gate reads.
        _touched_early = sorted({op.file for op in plan.operations})
        _src_meta: dict[str, tuple[str, str | None]] = {}
        for _f in _touched_early:
            _ls = _run("ls-tree", "HEAD", "--", _f)
            if _ls.ok and _ls.stdout.strip():
                _parts = _ls.stdout.split()
                # "<mode> <type> <oid>	<path>"
                _src_meta[_f] = (_parts[0], _parts[2])

        # -- the plan's side: reset to the target, apply, write --
        r2 = _run("reset", "--hard", base.stdout.strip())
        if not r2.ok:
            # the plan side cannot build on the right base — an
            # honest mismatch with the reason (git's side DID
            # succeed and is recorded)
            return _done(OracleVerdict.MISMATCH, git_tree=git_tree,
                         mismatch=["the scratch did not reset onto "
                                   "the target: "
                                   + r2.stderr.strip()[:120]])
        touched = sorted({op.file for op in plan.operations})
        texts = {}
        # RR24-51: plan_simulate's RR20-50 law, ported — the oracle
        # was the lone reader still splitting raw: the phantom
        # trailing "" inflated the oracle's _n_lines by one against
        # the simulate's (span acceptance disagreeing between the
        # two), and the join-back stripped POSIX trailing newlines
        # (write-tree hashing a NOEOL blob against git's — false
        # MISMATCH verdicts with zero content difference).
        eol = {}
        for f in touched:
            rb = _run("show", f":{f}")
            if rb.ok:
                ends_nl = rb.stdout.endswith("\n")
                eol[f] = ends_nl
                lines = rb.stdout.split("\n")
                if ends_nl:
                    lines.pop()       # the phantom after the final \n
                texts[f] = lines
        new_texts, structural = _apply_operations(
            texts, plan.operations)
        if structural:
            # the plan side could not construct — honestly a
            # mismatch, with the structural reasons
            return _done(OracleVerdict.MISMATCH, git_tree=git_tree,
                         mismatch=structural)
        for f, lines in new_texts.items():
            path = Path(scratch_repo) / f
            # RR18-40: an EMPTY result is a whole-file deletion —
            # writing "\n".join([]) staged a 0-byte blob instead
            # of removing the path, and every clean deletion
            # commit mismatched the oracle's tree.
            if not lines:
                if path.exists():
                    path.unlink()
                continue
            _mode, _src_oid = _src_meta.get(f, ("100644", None))
            if f not in eol:
                # a CREATED file (absent from the target index): the
                # source commit's blob decides the EOL (RR29-73)
                _sb = _run("show", _src_oid) if _src_oid else None
                eol[f] = (_sb.stdout.endswith("\n")
                          if (_sb is not None and _sb.ok) else True)
            if _mode == "120000":
                # a symlink creation: the blob content IS the target
                # path — materialize the link, not a regular file
                if path.exists() or path.is_symlink():
                    path.unlink()
                path.parent.mkdir(parents=True, exist_ok=True)
                import os as _os_sym
                _os_sym.symlink("\n".join(lines).rstrip("\n"), path)
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            body = "\n".join(lines)
            if eol.get(f, True):
                body += "\n"
            path.write_text(body, encoding="utf-8")
            # RR31-13: the mode materializes ABSOLUTELY — the old
            # promotion-only chmod (only 100755 → 0755) left a
            # DEMOTED file's previous executable bit intact
            # (write_text preserves an existing file's mode), so git
            # recorded 100755 and the oracle false-MISMATCHed a
            # correct plan.
            import os as _os_x
            _os_x.chmod(path, 0o755 if _mode == "100755" else 0o644)
        add = _run("add", "-A")
        wt = _run("write-tree")
        if not (add.ok and wt.ok):
            return _done(
                OracleVerdict.MISMATCH, git_tree=git_tree,
                mismatch=("the plan tree did not write: "
                          + (add.stderr or wt.stderr)
                          .strip()[:120]))
        plan_tree = wt.stdout.strip()

        if plan_tree == git_tree:
            return _done(OracleVerdict.CORRECT,
                         git_tree=git_tree, plan_tree=plan_tree)

        # -- unequal: diff the trees WHILE both exist in the
        #    scratch's ODB — the mismatch names its files --
        diff = _run("diff", "--name-only", git_tree, plan_tree)
        if not diff.ok:
            raise RuntimeError(
                "tree diff failed (never a fabricated verdict): "
                + diff.stderr.strip()[:200])
        names = [ln for ln in diff.stdout.splitlines() if ln]
        return _done(OracleVerdict.MISMATCH, git_tree=git_tree,
                     plan_tree=plan_tree,
                     mismatch=[f"tree differs: {n}" for n in names]
                     or ["tree differs with no named files"])
    finally:
        # ALWAYS DISCARD — same pattern as RP9, worktree-free
        if scratch_repo is not None:
            shutil.rmtree(scratch_repo.parent, ignore_errors=True)
            sessions_dir = scratch_repo.parent.parent
            if sessions_dir.is_dir() \
                    and not any(sessions_dir.iterdir()):
                sessions_dir.rmdir()
        _delete_anchors(git, session)
