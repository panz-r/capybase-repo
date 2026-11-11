"""M8 / RP9 (S29-313b, M8-I): TRANSACTIONAL PLAN SIMULATION —
P54's transactional pattern at TREE scale, wrapped over the
S29-200 session-ODB machinery (dryrun.py's established import of
the scratch lifecycle, followed here). simulate_plan(plan) ->
scratch tree + validation report; TEARDOWN ALWAYS DISCARDS.

THE TRANSACTION: the main repo is READ-ONLY throughout — the
simulation borrows its objects through the scratch's alternates,
and every speculative object (the edited blobs, the constructed
tree) lands in the scratch's own ODB. A discarded plan creates
ZERO persistent objects in the user's ODB: the teardown is a
plain rm of the session dir plus the anchor refs' deletion (a
discard is never a gc), and it runs on EVERY outcome, failure
paths included — the dryrun teardown pattern, worktree-free.

THE PIPELINE (the draft's stages, verbatim): scratch candidate
tree -> structural validation -> obligation accounting -> cheap
validators -> optional gate.

  construction — the scratch materializes plan.target_tree and
    the operations are applied; the tree_oid is written ONLY in
    the scratch (git add -A + write-tree).
  structural — the application itself is the check: every span
    fits its file, no two operations overlap in one file (the
    simulation RE-CHECKS what the plan verifier judges — never
    trusts the plan's own gates).
  obligation accounting — RP2's verify_replay_plan re-run over
    the plan + obligations (skipped honestly when the caller
    passes no obligations).
  cheap validators — the built-in brace-balance check over the
    touched code files plus any caller validators
    (name, callable(path, text) -> reasons).
  gate — the OPTIONAL acceptance gate
    (callable(tree_oid, texts) -> reasons); absent => skipped,
    and a skip never fails the simulation.
"""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from capybase.cross_commit import _language_for_path
from capybase.brace_utils import brackets_balanced_masked
from capybase.candidate_ref import (
    _create_session_odb, _delete_anchors, discard_session_scratch,
)
from capybase.git_backend import GitBackend
from capybase.replay_plan import ReplayPlan, verify_replay_plan
from capybase.session import new_session_id

#: the code files the built-in cheap validator brackets-checks
_CODE_EXTS = {".py", ".c", ".h", ".cpp", ".hpp", ".cc", ".rs",
              ".js", ".ts", ".go"}

#: the pipeline's registered order — the report's stages render in
#: THIS order regardless of execution interleaving (the structural
#: check runs before the tree writes; construction still reports
#: first because it is the pipeline's first stage)
_STAGE_ORDER = ("construction", "structural", "obligation_accounting",
                "cheap_validators", "gate")


def _ordered(stages) -> tuple:
    rank = {n: i for i, n in enumerate(_STAGE_ORDER)}
    return tuple(sorted(stages, key=lambda s: rank.get(s.name, 99)))


@dataclass(frozen=True)
class SimulationStage:
    name: str
    outcome: str          # "pass" | "fail" | "skipped"
    detail: str = ""


@dataclass(frozen=True)
class SimulationReport:
    """The simulation's account. ``tree_oid`` is the SCRATCH tree
    (its objects die with the teardown — the oid is the record,
    not a retrievable object); ``main_head_after`` is the
    transaction invariant's evidence."""

    ok: bool
    tree_oid: str = ""
    stages: tuple[SimulationStage, ...] = ()
    reasons: tuple[str, ...] = ()
    touched: tuple[str, ...] = ()
    main_head_after: str = ""

    def stage(self, name: str) -> SimulationStage:
        for s in self.stages:
            if s.name == name:
                return s
        return SimulationStage(name, "skipped", "never ran")


def _brace_validator(path: str, text: str) -> list[str]:
    if PurePosixPath(path).suffix.lower() not in _CODE_EXTS:
        return []
    if not brackets_balanced_masked(text, _language_for_path(path)):
        return [f"{path}: braces unbalanced after the edit"]
    return []


def texts_from_text(source, paths):
    """RF-706 (RR20-50/RR24-51/RR34-10): the ONE line space every
    plan judge and the landing ride — ``split("\\n")`` + conditional
    phantom pop (a POSIX-terminated blob's trailing "" cell inflated
    span arithmetic and appended spurious blanks on tail edits; a
    NOEOL blob must not gain a newline it never had). A path whose
    read is None (absent from the source, or a failed read) stays
    ABSENT from the result — the created-file law: an absent file is
    never ``[""]``. Returns ``(eol, texts)``: ``eol[path]`` is the
    write-back mirror's re-append bit (``endswith("\\n")``; the
    landing's True default for files the plan creates)."""
    eol, texts = {}, {}
    for f in paths:
        t = source(f)
        if t is None:
            continue
        eol[f] = t.endswith("\n")
        ls = t.split("\n")
        if eol[f]:
            ls.pop()          # the phantom after the final \n
        elif not t:
            # RR43-11 (RF-894): an EMPTY PRESENT file is [] — the
            # created-file law's own comment bans [""] for ABSENT
            # files while minting it for empty-present ones: one
            # phantom line, a (1,1) replace "fits", and injected
            # content lands in a file that has nothing to replace.
            ls = []
        texts[f] = ls
    return eol, texts


def _apply_operations(texts, operations):
    """Apply every operation to a copy of the texts; the
    application IS the structural check — span fit and pairwise
    overlap are judged in the ORIGINAL coordinates (an earlier
    replacement mutates line numbers; validating a later span
    against the mutated file would misjudge both checks), and the
    application runs per file in DESCENDING span order so original
    coordinates stay valid. Returns (new_texts, reasons) — reasons
    empty means the application was clean."""
    reasons: list[str] = []
    per_file: dict[str, list] = {}
    # RR44-11 (RF-894's completion): the full per-file op set with
    # declared indices, for the created-chain fit check — the validator
    # must count prior deltas in the APPLY order (ascending, stable on
    # equal starts), not the declared order: an order-permuted chain
    # ((1,0)[a,b,c] + (3,3)[X] + (1,2)[q]) validated clean in declared
    # order while the applier's ascending replay shrank the file under
    # X's original-coordinate span and it landed as a clamp-append
    # (['q','c','X'] — probed).
    _all_by_file: dict[str, list] = {}
    for _i, _op in enumerate(operations):
        _all_by_file.setdefault(_op.file, []).append(
            (_i, _op.span, _op))
    # RR27-05: files a prior operation CREATED in this batch — a
    # multi-part new file (header at (1,0), body appended at (2,1))
    # read its SECOND operation as "not in the target tree" and a
    # perfectly valid plan died in simulation.
    created_files: set[str] = set()
    for i, op in enumerate(operations):
        # RR16-26: a NEW FILE is a pure insertion at line 1 of a file
        # absent from the target tree — the only shape that can create
        # one (any other span on an absent file stays structurally
        # invalid: an insertion past line 1 cannot fit 0 lines, and a
        # replacement has nothing to replace). Before this, every
        # new-file operation died as "not in the target tree" and the
        # oracle turned that creation into a MISMATCH.
        lo, hi = op.span
        _is_insertion = hi == lo - 1
        _is_new_file = op.file not in texts and _is_insertion and lo == 1
        if op.file not in texts and not _is_new_file \
                and op.file not in created_files:
            reasons.append(f"{op.obligation_id}: {op.file} is not "
                           f"in the target tree")
            continue
        # RR-F-43: the patch-map span convention — an EMPTY span
        # (end == start - 1) is a PURE INSERTION before line `start`
        # (patch_map.types.Span's documented form; the plan view copies
        # it verbatim). The application slice below (lines[lo-1:hi])
        # already implements it — only this guard rejected it, failing
        # every plan carrying a pure-insertion transport (the commonest
        # change class: added functions/imports). hi < lo - 1 stays
        # malformed; an insertion may land at end-of-file
        # (len+1, len) but never beyond.
        # RR27-05: a file CREATED earlier in this batch has as many
        # lines as its creation ops contributed — the old texts-only
        # count read 0 and the chained append then failed span fit.
        # RR28-23 probe: the generator originally read len(op.content)
        # — the CURRENT op (the enclosing loop variable), summed once
        # per qualifying prior entry — not the prior op_'s content;
        # insertion-only chains passed by arithmetic accident while
        # any replace/append after a multi-line creation died in
        # validation (probe: header(1,0)[h1,h2] + append(3,2) ->
        # "does not fit (1 lines)").
        _n_lines = len(texts.get(op.file, ()))
        if op.file in created_files:
            # RR43-12 (RF-894): ONE coordinate system — the validator
            # replays NET deltas (the applier REPLACES: a (a,b) op's
            # delta is len(content) - (b-a+1); only a pure insertion
            # (b == a-1) contributes len(content)). The old
            # insertion-only count let a mid-chain replace-past-EOF
            # validate ("reasons=[]") and then APPEND in the
            # application — a silently mis-shaped landing.
            # RR44-11: the prior set is the APPLY order (ascending,
            # stable on equal starts — the applier's created-chain
            # sort), computed from the FULL per-file set: the declared
            # order's `a <= lo` admitted a LATER-declared SMALLER-start
            # op's shrink only when it happened to sit earlier in the
            # list (the permuted sibling RR43-12 fixed).
            _n_lines += sum(
                len(op_.content) - (b - a + 1 if b >= a else 0)
                for j, (a, b), op_ in _all_by_file.get(op.file, [])
                if (a, j) < (lo, i))
        if (lo < 1 or hi > _n_lines
                or (lo > hi and not _is_insertion)
                or (_is_insertion and lo > _n_lines + 1)):
            reasons.append(f"{op.obligation_id}: span ({lo}, {hi}) "
                           f"does not fit {op.file} "
                           f"({_n_lines} lines)")
            continue
        spans = [sp for (sp, _) in per_file.get(op.file, ())]
        # RR-N-21: the canonical overlap rule (duplicate same-line
        # insertions collide; the naive test let them pass silently).
        from capybase.replay_plan import _overlaps as _rp_overlaps
        if any(_rp_overlaps(op.span, (a, b)) for a, b in spans):
            reasons.append(f"{op.obligation_id}: span ({lo}, {hi}) "
                           f"overlaps another operation in "
                           f"{op.file}")
            continue
        if _is_new_file:
            created_files.add(op.file)
        per_file.setdefault(op.file, []).append((op.span, op))
    work = {p: list(ls) for p, ls in texts.items()}
    for f, ops in per_file.items():
        # RR16-26: a new file's ops carry no texts entry — the empty
        # list IS the pre-insertion file.
        lines = work.setdefault(f, [])
        # RR28-23: a CREATED file's chained ops live in ACCUMULATED
        # coordinates — the space the RR27-05 validation law counts
        # prior ops' content in — so the descending original-coordinate
        # order is invalid for them: a ≥3-op chain's tail REVERSES (a
        # slice start past the growing list's end clamps to append).
        # Ascending, stable on equal starts (list order — the exact
        # order the validator accumulated in), replays the chain as
        # validated; ordinary files keep the descending law, where
        # original coordinates stay valid.
        if f in created_files:
            ordered = sorted(ops, key=lambda x: x[0][0])
        else:
            ordered = sorted(ops, key=lambda x: x[0], reverse=True)
        for (lo, hi), op in ordered:
            lines[lo - 1:hi] = list(op.content)
    return work, reasons


def simulate_plan(plan: ReplayPlan, git: GitBackend, *,
                  obligations=(), validators=(), gate=None) \
        -> SimulationReport:
    """Simulate the plan transactionally. The teardown ALWAYS
    runs — an ok simulation and a failed one leave the same
    byte-identical main repo behind.

    Touched files are TEXT by construction (a binary change is an
    UNSUPPORTED operation kind and never carries a plan operation);
    the line-based application assumes as much. A plan with no
    operations simulates to the target tree itself — honestly ok,
    nothing to construct."""
    stages: dict[str, SimulationStage] = {}
    reasons: list[str] = []
    tree_oid = ""
    session = new_session_id()
    scratch_git: GitBackend | None = None
    scratch_repo: Path | None = None
    head_before = git.head_oid()
    touched = sorted({op.file for op in plan.operations})

    def _stage(name: str, outcome: str, detail: str = "") -> None:
        stages[name] = SimulationStage(name, outcome, detail)

    try:
        if not plan.target_tree:
            _stage("construction", "fail",
                   "plan identity missing (target_tree)")
            reasons.append("cannot simulate a plan without its "
                           "target tree identity")
            return SimulationReport(
                False, "", _ordered(stages.values()), tuple(reasons),
                tuple(touched), git.head_oid())

        # -- construction: the scratch materializes the target --
        scratch_git, scratch_repo = _create_session_odb(
            git, session, plan.source_commit, plan.target_tree)
        r = scratch_git._run(["read-tree", plan.target_tree],
                             what="simulate: read the target tree")
        if not r.ok:
            _stage("construction", "fail", r.stderr.strip()[:200])
            reasons.append("the target tree did not materialize")
            return SimulationReport(
                False, "", _ordered(stages.values()), tuple(reasons),
                tuple(touched), git.head_oid())
        r = scratch_git._run(["checkout-index", "-a", "-f"],
                             what="simulate: checkout the target")
        if not r.ok:
            _stage("construction", "fail", r.stderr.strip()[:200])
            reasons.append("the target files did not materialize")
            return SimulationReport(
                False, "", _ordered(stages.values()), tuple(reasons),
                tuple(touched), git.head_oid())
        # the scratch materialized — construction has PASSED its
        # materialization half (a later write failure overwrites
        # this record; a structural failure does not: the scratch
        # did materialize, the plan's spans were the problem)
        _stage("construction", "pass",
               "the scratch materialized the target tree")

        # -- structural: apply + re-check (never trust the plan) --
        # RR20-50/RF-706: the shared line space — split + conditional
        # phantom pop (the phantom inflated _n_lines by one and
        # appended a spurious blank line on tail edits; a NOEOL blob
        # must not gain a newline). A file the scratch cannot show
        # stays absent (the created-file law rides the helper).
        def _read(f):
            rb = scratch_git._run(
                ["show", f":{f}"], what="simulate: read a file")
            return rb.stdout if rb.ok else None

        eol, texts = texts_from_text(_read, touched)
        new_texts, structural = _apply_operations(
            texts, plan.operations)
        if structural:
            _stage("structural", "fail", "; ".join(structural)[:300])
            reasons.extend(structural)
        else:
            _stage("structural", "pass",
                   f"{len(plan.operations)} operation(s) applied "
                   f"cleanly")

        # write the edits + the tree — ONLY in the scratch's ODB
        if not structural:
            for f, lines in new_texts.items():
                path = Path(scratch_repo) / f
                # RR18-40: an EMPTY result is a whole-file deletion —
                # writing "\n".join([]) staged a 0-byte blob instead
                # of removing the path, and every clean deletion
                # commit mismatched the oracle's tree.
                if not lines:
                    if path.exists():
                        path.unlink()
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    body = "\n".join(lines)
                    if eol.get(f, True):
                        body += "\n"
                    path.write_text(body, encoding="utf-8")
            add = scratch_git._run(
                ["add", "-A"], what="simulate: stage the edits")
            wt = scratch_git._run(
                ["write-tree"],
                what="simulate: write the simulated tree")
            if add.ok and wt.ok:
                tree_oid = wt.stdout.strip()
                _stage("construction", "pass",
                       f"materialized; scratch tree "
                       f"{tree_oid[:12]}")
            else:
                _stage("construction", "fail",
                       (add.stderr or wt.stderr).strip()[:200])
                reasons.append("the simulated tree did not write")

        # -- obligation accounting: RP2's whole-plan judge re-run --
        if obligations:
            acct = verify_replay_plan(plan, obligations)
            if acct:
                _stage("obligation_accounting", "fail",
                       "; ".join(acct)[:300])
                reasons.extend(acct)
            else:
                _stage("obligation_accounting", "pass",
                       "coverage exactly-once over "
                       f"{len(obligations)} obligation(s)")
        else:
            _stage("obligation_accounting", "skipped",
                   "no obligations provided")

        # -- cheap validators: builtin brace balance + caller's --
        val_reasons: list[str] = []
        joined = {f: "\n".join(new_texts.get(f, texts.get(f, ())))
                  for f in touched}
        for f, text in sorted(joined.items()):
            val_reasons.extend(_brace_validator(f, text))
        for name, fn in validators:
            for f, text in sorted(joined.items()):
                try:
                    # RR27-05: a validator may return None (the
                    # universal clean-pass convention — the old loop
                    # iterated it and the except below read a CLEAN
                    # pass as 'validator raised TypeError'), a scalar
                    # error string (one message, not its characters),
                    # or an iterable of messages.
                    res = fn(f, text)
                    if res is None:
                        msgs: list = []
                    elif isinstance(res, str):
                        msgs = [res]
                    else:
                        msgs = list(res)
                    val_reasons.extend(
                        f"{name}: {m}" for m in msgs)
                except Exception as exc:  # noqa: BLE001 — a broken
                    # validator is a failed validator, never a crash
                    val_reasons.append(
                        f"{name}: validator raised {exc!r}")
        if val_reasons:
            _stage("cheap_validators", "fail",
                   "; ".join(val_reasons)[:300])
            reasons.extend(val_reasons)
        else:
            _stage("cheap_validators", "pass",
                   "brace balance + caller validators clean")

        # -- the optional gate --
        if gate is None:
            _stage("gate", "skipped", "no gate provided")
        elif not tree_oid:
            # nothing was constructed to gate — the failure is
            # already recorded where it happened; a gate over the
            # empty oid would be noise
            _stage("gate", "skipped",
                   "no simulated tree to gate")
        else:
            try:
                gate_reasons = list(gate(tree_oid, joined))
            except Exception as exc:  # noqa: BLE001 — a broken gate
                gate_reasons = [f"the gate raised {exc!r}"]
            if gate_reasons:
                _stage("gate", "fail",
                       "; ".join(gate_reasons)[:300])
                reasons.extend(gate_reasons)
            else:
                _stage("gate", "pass", "the gate accepted")

        # ok = the tree wrote AND no stage failed (a skipped gate
        # or skipped accounting never fails a simulation)
        ok = bool(tree_oid) and not any(s.outcome == "fail"
                                        for s in stages.values())
        return SimulationReport(
            bool(ok), tree_oid, _ordered(stages.values()), tuple(reasons),
            tuple(touched), git.head_oid())
    finally:
        # ALWAYS DISCARD — the dryrun teardown pattern, worktree-
        # free: the session dir dies by rm (a discard is never a
        # gc), the anchors with it, and the main repo's ODB is
        # byte-identical after ANY outcome
        if scratch_repo is not None:
            discard_session_scratch(scratch_repo)
        _delete_anchors(git, session)
