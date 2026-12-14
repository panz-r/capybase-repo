"""The series recovery seat and the counterfactual probe it runs (S30-81 to S30-88, M13).

Moved verbatim from orchestrator.py, whose byte tripwire it was crowding.
The orchestrator keeps a delegating method under each old name.
"""

from __future__ import annotations

from pathlib import Path

from capybase.adoption import ADOPTED
from capybase.journal import exc_text

#: THE speculation worktree root, one name for every seat that mints
#: or sweeps it: the cross-restart sweep matches, by string identity,
#: the roots the fork and the counterfactual probe created — a
#: literal renamed at one site would leak every leftover worktree.
SPEC_WORKTREES_DIR = "spec-worktrees"


def series_store_path(orch) -> Path:
    """RP17: the series store at the REPO-LEVEL state root —
    derived by walking up from the (possibly worktree) repo to
    the MAIN repo (.git a directory, not a worktree pointer),
    so the store survives candidate-mode worktrees AND spans
    the series' sessions (a retry is the same series; a
    session-rooted store would never see it)."""
    p = Path(orch.git.repo).resolve()
    git_file = p / ".git"
    if git_file.is_file():
        # a linked worktree: the pointer names its repo's
        # gitdir (<repo>/.git/worktrees/<name>)
        import re as _re
        m = _re.search(r"gitdir:\s*(.+)",
                       git_file.read_text(
                           encoding="utf-8",
                           errors="replace"))
        if m:
            gd = Path(m.group(1).strip())
            p = gd.parent.parent.parent
    # candidate mode lands the orchestrator in a SESSION
    # SCRATCH repo (<main>/.rebase-agent/sessions/<sid>/repo)
    # or its worktree — the series store belongs to the USER's
    # repo: climb out of the state tree to the first path
    # above .rebase-agent
    parts = p.parts
    if ".rebase-agent" in parts:
        p = Path(*parts[:parts.index(".rebase-agent")])
    return p / ".rebase-agent" / "series_lineage.jsonl"


def consult_series_lineage(orch, view: dict) -> None:
    """RP17: the CONSULT half — later commits' planning reads
    the series' accumulated correspondence, VERIFIED before
    any use (RP7's discipline): the current region must still
    FIT and hold the content it was written with (the evidence
    hash); a drifted region is STALE — excluded and counted,
    never trusted. A HIT is a verified entry whose ORIGINAL
    span equals an obligation's SOURCE span (the stacked-edit
    shape: C2 edits C1's code). Journals series_lineage_used
    per consult (the funnel dedups by commit)."""
    import hashlib as _hl
    import re as _re
    from capybase.series_lineage import (
        SeriesLineageStore,
        latest_lineages,
    )
    path = (orch._series_store_path())
    if not path.is_file():
        return
    store = SeriesLineageStore(path)
    entries = store.load()
    if not entries:
        return
    texts = view["target_texts"]
    # RR61-04: the module judge's TREE IDENTITY — the promotion
    # protocol needs the tree being verified against; empty on
    # any git failure (an empty identity never promotes, the
    # module's own staleness law)
    try:
        tree_id = orch.git._run_ok(
            ["rev-parse", f"{view.get('head')}^{{tree}}"],
            what="consult: target tree").strip()
    except Exception:  # noqa: BLE001 — fail-open, never the consult
        tree_id = ""
    # RR61-04: the ENTITY LEG — the module judge's bracket check,
    # armed for entity-bearing entries (the live writer produces
    # region-only entries where it is a no-op by design; the
    # wiring exists so a future entity-bearing writer cannot
    # outlive the module's own contract — the inline check
    # could not see a renamed entity under a matching digest)
    from capybase.series_lineage import verify_lineage
    # RR16-13: (path, span) pairs — the old bare-span set collided
    # across files (File A's (10, 20) matched File B's lineage hit).
    src_spans = {(o.path, o.source_span)
                 for o in view["obligations"]}
    hits = stale = 0
    from capybase.series_lineage import _lines as _sl_lines
    for e in latest_lineages(entries):
        # RR33-27: the RR16-43-diseased split("\n") lived here —
        # a VANISHED file fit [""] (span (1,1) verified) while
        # the digest belt is conditional and tag-less foreign
        # records skip it, so a dead correspondence counted a
        # lineage hit (fail-unsafe on the funnel's success
        # metric). The convention's own helper: a missing file
        # fits nothing; a tag-less record needs the digest.
        lines = _sl_lines(texts.get(e.current.path) or "")
        cur = e.current.span
        if not (1 <= cur[0] <= cur[1] <= len(lines)):
            stale += 1          # the region drifted away
            continue
        m = _re.search(r"region sha256:([0-9a-f]+)",
                       "\n".join(e.evidence))
        if m:
            current_digest = _hl.sha256(
                "\n".join(lines[cur[0] - 1:cur[1]])
                .encode("utf-8",
                        "surrogateescape")).hexdigest()
            if current_digest != m.group(1):
                stale += 1      # the content moved on
                continue
        else:
            stale += 1  # no digest evidence — unverifiable, no hit
            continue
        if (e.current.entity or e.original.entity) and any(
                "brackets entity" in r
                for r in verify_lineage(
                    e, original_texts=texts, current_texts=texts)):
            stale += 1      # the entity moved or was renamed —
            continue        # the module judge's leg
        if (e.original.path, e.original.span) in src_spans:
            hits += 1
            # RR61-04: THE PROMOTION APPEND — the module's own
            # protocol ("a fresh copy carrying the new
            # last_verified_tree ... persisting the promotion is
            # the caller's append") finally executing: a
            # verified hit against this tree persists as the
            # entry's fresh copy; latest_lineages dedups the
            # superseded states on every later read
            if tree_id:
                try:
                    from dataclasses import replace as _dc_r
                    store.append(_dc_r(
                        e, last_verified_tree=tree_id))
                except Exception:  # noqa: BLE001 — fail-open
                    pass
    orch._shadow_emit(
        "series_lineage_used",
        {"commit": view["stopped"], "hits": hits,
         "stale": stale}, orch.step)


def speculation_journal(orch):
    """S30-83: THE SESSION'S SPECULATION JOURNAL — M13-12's
    namespaced append law: speculative work forks into internal
    refs (refs/capybase/spec/<sid>/... — the journal's own
    minting) and its telemetry rides the SESSION journal under
    the speculation_ namespace, so the primary readers (the
    funnel, the jury) filter it from the authoritative flow by
    one prefix. Built lazily, ONCE per session; the bridge's
    sink is best-effort (telemetry-never-blocks)."""
    j = getattr(orch, "_spec_journal", None)
    if j is None:
        from capybase.escalation_snapshot import (
            BridgedSpeculationJournal,
        )

        def _sink(ev):
            orch.journal.emit(
                "speculation_"
                + ev.kind.removeprefix("spec_"),
                {"branch_ref": ev.branch_ref,
                 "detail": ev.detail,
                 "resources": ev.resources},
                step_index=orch.step)

        j = BridgedSpeculationJournal(
            orch.session_id, _sink)
        # S30-121: THE CROSS-RESTART NAMESPACE SWEEP (the
        # registered note, built): a RESUMED session reuses
        # its sid while the journal's in-memory mint counter
        # (history compressed)
        try:
            _ns = f"refs/capybase/spec/{orch.session_id}"
            _names = orch.git._run_raw(
                ["for-each-ref", "--format=%(refname)", _ns]
            ).decode("utf-8", "replace").split()
            _swept = 0
            _wts = 0
            _wt_root = orch.paths.root / SPEC_WORKTREES_DIR
            for _name in _names:
                try:
                    orch.git._run_raw(
                        ["update-ref", "-d", _name])
                    _swept += 1
                except Exception:  # noqa: BLE001
                    pass
                _wt = _wt_root / _name.rsplit("/", 1)[-1]
                if _wt.exists():
                    try:
                        orch.git._run_raw(
                            ["worktree", "remove", "--force",
                             str(_wt)])
                        _wts += 1
                    except Exception:  # noqa: BLE001
                        import shutil as _sh
                        _sh.rmtree(_wt, ignore_errors=True)
                        if not _wt.exists():
                            _wts += 1
            orch.journal.emit(
                "spec_refs_swept",
                {"swept": _swept, "worktrees": _wts},
                step_index=orch.step)
        except Exception:  # noqa: BLE001 — best-effort
            try:
                orch.journal.emit(
                    "spec_refs_swept",
                    {"status": "listing_failed"},
                    step_index=orch.step)
            except Exception:  # noqa: BLE001
                pass
        orch._spec_journal = j
    return j


def open_speculative_branch(orch, origin_oid: str):
    """S30-84: the acting stage's FORK — an isolated worktree
    at the origin (the rewind point) under the session scratch,
    bookmarked by the speculation journal's minted ref, the
    branch_attempted event through the S30-83 bridge. The
    authoritative repo is never touched."""
    from capybase.speculative_branch import (
        open_speculative_branch,
    )
    return open_speculative_branch(
        orch.git.repo, orch._speculation_journal(), origin_oid,
        orch.paths.root / SPEC_WORKTREES_DIR)


def close_speculative_branch(orch, branch, *,
                              counter_evidence: str = "") -> dict:
    """S30-84: the FORK's teardown — the outcome event (with
    the branch's REAL charged total) through the bridge, the
    worktree removed, the bookmark deleted. Returns the
    teardown report (the events — already journaled — are the
    record; a teardown failure never raises here)."""
    from capybase.speculative_branch import (
        close_speculative_branch,
    )
    return close_speculative_branch(
        orch.git.repo, orch._speculation_journal(), branch,
        counter_evidence=counter_evidence)


def checkout_adoption_branch(orch, branch_ref: str) -> None:
    """THE ADOPTION'S RESUME CHECKOUT (the S30-122 reconcile shares
    it): checkout the BRANCH, never its commit — `git checkout
    refs/heads/topic` names a commit and git detaches HEAD (the
    branch ref and the worktree stand at the tip, but on no branch;
    the next commit by the user or by the tool lands on a detached
    head). The short name attaches."""
    orch.git._run_raw(["checkout", "-q",
                       branch_ref.removeprefix("refs/heads/")])


def maybe_adopt_counterfactual(orch, out, plan, position
                                ) -> None:
    """S30-88: THE ADOPTION SEAT (M13-17, the designed
    consumer of the S30-87 candidate): a vanished-failure
    counterfactual's trajectory either adopts ATOMICALLY or
    not at all — the CAS against the S30-76 frozen snapshot
    (the world must not have moved since the pause), the
    series-prefix verification over the candidate's steps
    (the plan's item identities, all valid, the focal now
    accepted), and THE ATOMIC SWITCH — the single update-ref
    of the authoritative branch to the kept bookmark's tip IS
    the atomic move (the abort/checkout after are resume
    mechanics, journaled separately). On success: the closed
    invalidation set + resume NORMAL git-first. On ANY fail:
    the all-fail report through the bridged journal and the
    kept bookmark deleted — nothing merged."""
    from capybase.adoption import SeriesAdoption
    from capybase.speculative import (
        BRANCH_PASSED,
        SpeculativeOutcome,
    )
    snapshot = getattr(orch, "_original_escalation_snapshot",
                       None)
    if snapshot is None:
        orch._series_recovery_decline(
            "no frozen escalation snapshot — the adoption CAS "
            "has no reference")
        return
    branch_ref = orch._rebase_head_name()
    if not branch_ref:
        orch._series_recovery_decline(
            "the paused rebase's branch name is unreadable — "
            "the adoption switch has no branch to move")
        return
    from types import SimpleNamespace
    candidate = SpeculativeOutcome(
        outcome=BRANCH_PASSED,
        steps=[SimpleNamespace(commit=sha, locally_valid=valid)
               for sha, valid in out.steps])
    spec_journal = orch._speculation_journal()

    def _switch():
        # THE atomic move — one update-ref, nothing else; the
        # abort/checkout live AFTER the adoption (resume
        # mechanics), never inside the switch
        orch.git._run_raw(
            ["update-ref", branch_ref, out.trajectory_tip])
        return True

    def _cleanup():
        # the all-fail deletion of the kept bookmark (the
        # injected cleanup over the minted ref)
        try:
            orch.git._run_raw(["update-ref", "-d", out.ref])
            return [out.ref]
        except Exception:  # noqa: BLE001 — best-effort
            return []

    _pos = {c.sha: i for i, c in enumerate(plan.commits)}
    origin_position = _pos.get(out.steps[0][0], -1) \
        if out.steps else -1
    # S30-112: THE ADMISSION GATE'S COMPOSITION (M13-15, the
    # registered seat): the counterexample's series
    # constraints checked over the trajectory's touched files
    # — violations ELIMINATE the alternative from THIS
    # speculative search (the named decline + the bookmark
    # deleted, the leave-no-trace law); the local verdict is
    # the probe's own and NEVER flipped. No cx (a stored
    # alternative, not a generated one): the gate skips, the
    # adoption event carries no_counterexample
    cx = getattr(orch, "_last_series_counterexample", None)
    admission = None
    if cx is not None:
        from capybase.backward_feed import (
            admission_over_trajectory,
            series_rename_links,
        )
        traj_files = set()
        for sha, _valid in out.steps:
            i = _pos.get(sha)
            if i is not None:
                traj_files.update(plan.commits[i].files)
        # S30-117: THE RENAME-AWARE MAINTAINS MAP — the plan's
        # composed identity links (series_rename_links: every
        # commit's rename facts — the file-identity evolution
        # is a SERIES fact, not the trajectory's: a constraint
        # may name a pre-rename path while the trajectory
        # touched only its current name). The same immutable
        # evidence class as the file lists; walked both
        # directions in the gate, bounded and cycle-guarded.
        series_renames = series_rename_links(plan)
        admission = admission_over_trajectory(
            cx, traj_files, local_verdict=True,
            renames=series_renames or None)
        orch.journal.emit(
            "series_admission",
            {"counterexample_id": cx.counterexample_id,
             "decision": admission.decision,
             "violations": len(admission.violations),
             "trajectory_paths": len(traj_files),
             "rename_links": len(series_renames)},
            step_index=orch.step)
        if admission.eliminated:
            try:
                orch.git._run_raw(["update-ref", "-d",
                                   out.ref])
            except Exception:  # noqa: BLE001 — best-effort
                pass
            orch._series_recovery_decline(
                "the alternative ELIMINATED from the "
                "speculative search — a series constraint "
                "found no mappable evolution path in the "
                "trajectory")
            return
    adoption = SeriesAdoption(
        snapshot, spec_journal, switch=_switch,
        cleanup=_cleanup)
    try:
        result = adoption.adopt(
            orch.git.head_oid(), plan,
            origin_position=origin_position,
            escalation_position=position,
            branch=candidate)
    except Exception as exc:  # noqa: BLE001 — never blocks
        orch.journal.emit(
            "series_recovery_error",
            {"error": f"adoption raised: "
                      f"{type(exc).__name__}: "
                      f"{exc_text(exc, 140)}"},
            step_index=orch.step)
        return
    if result.outcome == ADOPTED:
        # the resume mechanics: the pause is obsolete (the
        # adopted trajectory completed the replay). ORDER IS
        # LOAD-BEARING (the S30-88 pin catch): `rebase
        # --abort` RESTORES the branch to ORIG_HEAD — it would
        # CLOBBER the switch if run bare. Abort first (the
        # branch momentarily old — the session is
        # single-threaded here), then RE-APPLY the tip and
        # land the worktree. Failures are operational (the
        # adoption itself already happened and is journaled
        # with its recorded tip).
        try:
            orch.git._run_raw(["rebase", "--abort"])
            orch.git._run_raw(
                ["update-ref", branch_ref,
                 out.trajectory_tip])
            checkout_adoption_branch(orch, branch_ref)
            resumed = "normal_git_first"
            # THE HANDOFF: the adoption resolved the escalation the
            # caller's result still carries — rebase() reads this flag
            # beside the event and returns the adopted state as the
            # completed result it is (its abort-on-escalation rollback
            # would otherwise reset the adopted branch to the backup
            # ref in the same run the adoption landed). It rides the
            # RESUME: set only after the abort/ref/checkout all ran —
            # set beside the event over a FAILED resume it declared
            # "rebase completed" over a worktree still paused in
            # conflict — so the corner falls to the interactive loop
            # and the rollback, which retry the abort and fail loudly.
            orch._series_adoption_resolved = True
        except Exception as exc:  # noqa: BLE001
            resumed = (f"resume_mechanics_failed: "
                       f"{str(exc)[:100]}")
        # THE INVALIDATION ACT (the S30-88b review): the event
        # must not CLAIM what did not happen — the one
        # target-relative state existing in the session today
        # is the choice-point STORE (its tree stand-ins
        # reference the ABANDONED trajectory — M13's law:
        # target-relative evidence from the abandoned
        # trajectory is never trusted). Reset it; the record
        # survives in the journal's retention events. The
        # list's other members (the projection anchor, the
        # lineage proofs, the routing state) have no session
        # instances yet — their dropping lands with them.
        try:
            from capybase.choice_points import ChoicePointStore
            orch.journal.series_choice_points = \
                ChoicePointStore()
            store_reset = True
        except Exception:  # noqa: BLE001 — best-effort, named
            store_reset = False
        # S30-105: THE RESERVE RIDES THE ADOPTION (the
        # advisory's second acting consumer): the scheduler's
        # optional-budget reservation, consumed at the one
        # seat that STARTS a future (adopting the speculative
        # trajectory) — as metadata on the event (the current
        # resolution's budget is never reduced). Both figures,
        # the reservation and what remained at the adoption, are
        # the event's: nothing reads them off the orchestrator.
        adv = getattr(orch, "_scheduler_advisory", None)
        from capybase.scheduler_advisory import RESERVE_NONE
        reservation = adv.budget_reservation \
            if adv is not None else RESERVE_NONE
        remaining_at_adoption = adv.remaining \
            if adv is not None else 0
        orch.journal.emit(
            "series_adoption",
            {"outcome": result.outcome,
             "branch": branch_ref,
             "tip": out.trajectory_tip,
             "invalidated": result.invalidated,
             "store_reset": store_reset,
             "resumed": resumed,
             "budget_reservation": reservation,
             "budget_remaining": remaining_at_adoption,
             "admission": admission.decision
             if admission is not None else
             "no_counterexample"},
            step_index=orch.step)
        return
    # ALL-FAIL: the report (the untouched snapshot verbatim +
    # the backtracking audit) and the bookmark is GONE
    report = adoption.all_fail_report()
    orch.journal.emit(
        "series_adoption",
        {"outcome": result.outcome,
         "reason": result.reason[:200],
         "branch": branch_ref,
         "charges": report.get("backtracking_audit", {})
                    .get("charges"),
         "refs_deleted": report.get("backtracking_audit", {})
                          .get("speculative_refs_deleted")},
        step_index=orch.step)


def series_recovery_decline(orch, reason: str) -> None:
    try:
        orch.journal.emit(
            "series_recovery_declined", {"reason": reason},
            step_index=orch.step)
    except Exception:  # noqa: BLE001 — journaling best-effort
        pass


def series_recovery_disposition(orch) -> "tuple[str, str]":
    """The escalation's disposition, DERIVED STRUCTURALLY from
    the journaled stop_decision AT THE ESCALATION'S OWN STEP
    (the closed reason vocabulary — never free text). A stop
    decision from an EARLIER step is not this escalation's
    cause — a session can absorb an earlier unit-level stop
    via a fallback and continue, and the S30-81b probe showed
    the last-regardless-of-step read misattributing the class
    exactly that way. (disposition, structural_reason);
    ('', reason) declines."""
    try:
        events = orch.journal.read_events()
    except Exception:  # noqa: BLE001
        return "", "the journal cannot be read"
    last = None
    for e in events or []:
        if getattr(e, "event_type", None) != "stop_decision":
            continue
        p = getattr(e, "payload", None) or {}
        if not p.get("stop"):
            continue
        if getattr(e, "step_index", None) != orch.step:
            continue        # another step's decision — not this
            #               # escalation's cause
        last = p.get("reason") or ""
    if not last:
        return "", ("no structural stop decision at this "
                    "escalation's step — the disposition is "
                    "undecidable")
    mapped = orch._STOP_DISPOSITIONS.get(last)
    if mapped is None:
        return "", (f"the structural stop reason {last!r} has "
                    "no disposition mapping")
    return mapped, last


def maybe_run_counterfactual(orch, plan, position, st,
                              upstream, base, sel) -> None:
    """S30-86: THE PROBE'S SEAT — after the origin selection,
    a within-horizon origin's STORED alternative is realized
    in the speculative fork (S30-85's probe over S30-84's
    lifecycle, events through S30-83's bridge): the outcome
    rides the series_counterfactual event with the REAL charge
    and the UPGRADED attribution level (M13-11: upgrade-only
    by counterfactual). ACTS in scratch only; never blocks the
    escalation handling; every decline NAMED."""
    if not getattr(getattr(orch.config, "future", None),
                   "enable_speculative_probe", False):
        return
    from capybase.backtrack import WITHIN_HORIZON
    if (sel is None or sel.selected is None
            or sel.probe != WITHIN_HORIZON):
        return      # nothing selected for the cheap probe —
        #           # the selection event already said so
    try:
        store = getattr(orch.journal, "series_choice_points",
                        None)
        point = (store.get(sel.selected.choice_point_key)
                 if store is not None else None)
        if point is None:
            orch._series_recovery_decline(
                "the selected origin's choice point is no "
                "longer in the session store")
            return
        alt = next((a for a in point.alternatives
                    if a.material), None)
        if alt is None:
            # S30-91: the on-demand generation (M13-15's model
            # seam) — the no-material decline's consumer; its
            # own declines are named inside
            alt = orch._generate_alternative_on_demand(
                point, plan, position, st, sel)
            if alt is None:
                return
        path = orch._path_from_fingerprint(
            point.plan_fingerprint)
        pos = {c.sha: i for i, c in enumerate(plan.commits)}
        origin_position = pos.get(sel.selected.replay_item)
        if origin_position is None or origin_position >= \
                position:
            orch._series_recovery_decline(
                "the selected origin is not an earlier series "
                "item")
            return
        from capybase.counterfactual_probe import (
            marker_counts,
            run_counterfactual,
        )
        counts = marker_counts(
            orch.git.repo,
            {p for (p, _s, _m, _b) in st.stages})
        out = run_counterfactual(
            orch.git.repo, orch._speculation_journal(),
            plan, origin_position=origin_position,
            through_position=position,
            onto_oid=upstream, base_oid=base,
            path=path, alternative_text=alt.material,
            authoritative_state=st,
            authoritative_counts=counts,
            worktree_root=orch.paths.root / SPEC_WORKTREES_DIR)
        upgraded = ""
        if out.outcome:
            from capybase.attribution import (
                attribute_escalation,
            )
            upgraded = attribute_escalation(
                point, plan=plan,
                escalation_item=st.rebase_head,
                counterfactual=out.outcome).level
        orch.journal.emit(
            "series_counterfactual",
            {"outcome": out.outcome,
             "reason": out.reason[:200],
             "charged": out.charged,
             "ref": out.ref,
             "alternative": alt.candidate_identity,
             "upgraded_level": upgraded},
            step_index=orch.step)
        # S30-88: a vanished-failure candidate either adopts
        # atomically or not at all (the CAS/prefix/switch over
        # the S30-87 candidate facts)
        if out.trajectory_tip and out.steps:
            orch._maybe_adopt_counterfactual(
                out, plan, position)
    except Exception as exc:  # noqa: BLE001 — never blocks
        try:
            orch.journal.emit(
                "series_recovery_error",
                {"error": f"{type(exc).__name__}: "
                          f"{exc_text(exc, 160)}"},
                step_index=orch.step)
        except Exception:  # noqa: BLE001
            pass


def series_recovery_consider(orch, result) -> None:
    """S30-81: THE RECOVERY LOOP'S READ-ONLY STAGES at the
    escalation tail (after the S30-76 freeze) — the series
    discovery over the C-0A substrate (the refs + the stopped
    state via rewind_replay's own reader), the M13-11
    eligibility gate + attribution over the session's retained
    choice points, and the M13-13 origin selection. Every
    decline is NAMED and journaled; NOTHING ACTS (the
    speculative-branch and CAS-adoption stages are later
    seats). Considered ONCE per session (the same pause-point
    law as the freeze); NEVER BLOCKS the escalation handling."""
    if not getattr(result, "escalated", False):
        return
    if not getattr(getattr(orch.config, "future", None),
                   "enable_series_recovery", False):
        return
    # the escalation's reason — the counterexample's witness
    # when the on-demand generation runs (captured ungated:
    # the generation may be armed without the freeze)
    orch._last_escalation_reason = str(
        getattr(result, "reason", "") or "")
    if getattr(orch, "_series_recovery_considered", False):
        return          # one session, one consideration
    orch._series_recovery_considered = True
    try:
        from capybase.rewind_replay import capture_stopped_state
        repo = orch.git.repo
        st = capture_stopped_state(repo)
        if st is None:
            orch._series_recovery_decline(
                "the repo is not a rebase stopped in conflict")
            return
        # THE SERIES DISCOVERY (the C-0A1 law, live): only the
        # ancestry-preserving materialization carries the
        # refs; the flattened shape has no rewindable series
        from capybase.lookahead import _git_bounded, plumbing_env
        def _rev(*a):
            r = _git_bounded(
                ["git", "-C", str(repo), *a],
                cwd=repo, timeout=60, env=plumbing_env(), text=True)
            return r.stdout.strip() if r.returncode == 0 else ""
        topic = _rev("rev-parse", "--verify",
                     "refs/heads/topic^{commit}")
        upstream = _rev("rev-parse", "--verify",
                        "refs/heads/upstream^{commit}")
        if not topic or not upstream:
            orch._series_recovery_decline(
                "no series context in this repo (the flattened "
                "shape has no rewindable series)")
            return
        base = _rev("merge-base", upstream, topic)
        if not base:
            orch._series_recovery_decline(
                "no merge-base between the series refs")
            return
        from capybase.series_plan import build_series_plan
        plan = build_series_plan(repo, base, topic)
        pos = {c.sha: i for i, c in enumerate(plan.commits)}
        position = pos.get(st.rebase_head)
        if position is None:
            orch._series_recovery_decline(
                "the stopped pick is not a first-parent series "
                "item — the escalation has no series position")
            return
        # S30-89: THE SCHEDULER'S FORECAST REGISTRATION (M13-6)
        # — PURE METADATA for the scheduler (reserve OPTIONAL
        # future budget, front-load analysis, warm caches),
        # journaled at the position; it NEVER gates acceptance,
        # ranks candidates, or waives any validation (the
        # earned-LOW law: absence of evidence is never LOW).
        # The LOOKAHEAD leg (S30-90): the bounded dry
        # replay within M13-5's horizon — the dynamic LOW
        # basis; the classifications ride the event.
        try:
            from capybase.forecast import (
                forecast_future_conflicts,
            )
            from capybase.lookahead import LookaheadProvider
            from capybase.series_plan import (
                build_downstream_map,
            )
            _dmap = build_downstream_map(plan, position)
            _remaining = len(plan.commits) - 1 - position
            # THE LOOKAHEAD LEG (S30-90): the bounded dry replay
            # of the next commits (M13-5's horizon of two)
            # against the BUILT PREFIX's tree — the dynamic
            # LOW basis; the provider runs in throwaway
            # scratches under its own Budget, never touching
            # the authoritative repo
            _ev = None
            _dry_run_skipped = ""
            if _remaining > 0:
                _nxt = [plan.commits[position + 1 + k].sha
                        for k in range(min(2, _remaining))]
                if orch._prefetch_dry_run_objects(
                        st.head_tree, _nxt):
                    _prov = LookaheadProvider(orch.git.repo)
                    _ev = (
                        _prov.simulate_two(
                            st.head_tree, _nxt[0], _nxt[1])
                        if len(_nxt) == 2 else
                        [_prov.simulate_next(
                            st.head_tree, _nxt[0])])
                else:
                    _dry_run_skipped = (
                        "the dry run's objects were unavailable "
                        "(a partial clone) — the lookahead leg "
                        "skipped, never guessed")
            _fc = forecast_future_conflicts(
                dmap=_dmap, lookahead=_ev, remaining=_remaining)
            if _dry_run_skipped:
                _fc.unknown_reasons.append(_dry_run_skipped)
            # S30-102: the label stashed for the scheduler's
            # advisory seat (the consumption half of the
            # registration); a failed forecast block leaves no
            # stash and the advisory reads UNKNOWN (the honest
            # default, never a silent LOW)
            orch._series_forecast_label = _fc.label
            orch.journal.emit(
                "series_forecast",
                {"label": _fc.label, "basis": _fc.basis,
                 "kind": _fc.kind,
                 "sensitive_regions": _fc.sensitive_regions,
                 "unknown_reasons": list(_fc.unknown_reasons),
                 "lookahead": [e.classification
                               for e in (_ev or [])],
                 "series_position": position,
                 "remaining": _remaining},
                step_index=orch.step)
        except Exception as exc:  # noqa: BLE001 — metadata
            # never blocks the recovery stages, but the
            # swallow is OBSERVABLE (fail-open observable — a
            # vanished forecast is a silent exclusion wearing
            # telemetry's coat)
            try:
                orch.journal.emit(
                    "series_recovery_error",
                    {"error": f"forecast: {type(exc).__name__}: "
                              f"{exc_text(exc, 140)}"},
                    step_index=orch.step)
            except Exception:  # noqa: BLE001
                pass
        # S30-97: THE M14-5 COMPOSITION, SLICE 1 — the
        # recovery loop's SIBLING EVIDENCE (the same
        # transformation the stopped commit performs at its
        # other sites — the exact-pair fuel S30-96 proved
        # plentiful). OBSERVABLE, NEVER-BLOCKING, counts only
        # on the event; the full material is stashed for the
        # on-demand generation seam (slice 2). Runs BEFORE the
        # choice-points gate: it is independent evidence and
        # lands even when the loop declines.
        orch._maybe_mine_sibling_evidence(plan, position, st)
        # S30-102: THE SCHEDULER'S ADVISORY (the M14-4
        # consumption half) — the registered metadata (the
        # forecast label; the sibling tier) becomes the
        # scheduler's preparation disciplines, journaled as
        # PURE METADATA: never a gate, never a rank, never a
        # waived validation
        try:
            from capybase.forecast import UNKNOWN as _UNK
            from capybase.scheduler_advisory import (
                scheduler_advisory,
            )
            from capybase.sibling_evidence import TIER_ABSTAIN
            _tier = getattr(orch, "_series_sibling_plan",
                            None)
            _adv = scheduler_advisory(
                forecast_label=getattr(
                    orch, "_series_forecast_label", _UNK),
                sibling_tier=_tier.support_tier_label
                if _tier is not None else "",
                remaining=len(plan.commits) - 1 - position)
            orch._scheduler_advisory = _adv
            orch.journal.emit(
                "series_scheduler_advisory",
                {"forecast_label": _adv.forecast_label,
                 "sibling_tier": _adv.sibling_tier
                 or TIER_ABSTAIN,
                 "remaining": _adv.remaining,
                 "budget_reservation":
                     _adv.budget_reservation,
                 "prefetch_remaining":
                     _adv.prefetch_remaining,
                 "front_load": _adv.front_load},
                step_index=orch.step)
        except Exception as exc:  # noqa: BLE001 — metadata
            try:
                orch.journal.emit(
                    "series_recovery_error",
                    {"error": f"scheduler advisory: "
                              f"{type(exc).__name__}: "
                              f"{exc_text(exc, 140)}"},
                    step_index=orch.step)
            except Exception:  # noqa: BLE001
                pass
        # S30-105: THE PREFETCH EXECUTION (the advisory's
        # first ACTING consumer — the caches-warm discipline)
        orch._maybe_execute_prefetch(plan, position)
        store = getattr(orch.journal, "series_choice_points",
                        None)
        points = list(store.points()) if store is not None else []
        if not points:
            orch._series_recovery_decline(
                "no retained choice points in the session")
            return
        disposition, structural = \
            orch._series_recovery_disposition()
        if not disposition:
            orch._series_recovery_decline(structural)
            return
        # THE INTERACTION SIGNAL (S30-82's rework): a retained
        # choice whose SERIES COMMIT touches a path still
        # unmerged at the escalation — the overlap read from
        # the PLAN's extraction (the point's files), not from a
        # path identity on the point (the points are
        # commit-keyed now; a point outside the plan — the
        # path-fallback shape — contributes nothing,
        # fail-closed)
        unmerged = {p for (p, _s, _m, _b) in st.stages}

        def _interacts(pt):
            i = pos.get(pt.replay_item)
            if i is None:
                return False
            return bool(
                set(plan.commits[i].files) & unmerged)

        interaction = any(_interacts(p) for p in points)
        from capybase.attribution import (
            attribute_escalation_over_points,
        )
        records, why = attribute_escalation_over_points(
            disposition, interaction, points, plan=plan,
            escalation_item=st.rebase_head)
        orch.journal.emit(
            "series_attribution",
            {"disposition": disposition,
             "structural_reason": structural,
             "interaction_evidence": interaction,
             "gate": why,
             "records": len(records),
             "levels": {lvl: sum(1 for r in records
                                 if r.level == lvl)
                        for lvl in sorted(
                            {r.level for r in records})},
             "escalation_item": st.rebase_head,
             "series_position": position,
             "series_length": len(plan.commits)},
            step_index=orch.step)
        if not records:
            return          # the gate's reason already rode
        from capybase.backtrack import select_origin
        # RR38-57: the session's RETAINED choice points ride —
        # without them on_demand journaled True for every origin
        # whose stored alternative was just used (the ranking's
        # cost term read 0 for every candidate).
        _cp_store = getattr(
            getattr(orch, "journal", None),
            "series_choice_points", None)
        sel = select_origin(
            plan, records, position,
            choice_points=_cp_store.points()
            if _cp_store is not None else ())
        orch.journal.emit(
            "series_origin_selection",
            {"selected": sel.selected.replay_item
             if sel.selected is not None else None,
             "probe": sel.probe,
             "distance": sel.distance,
             "stopped_by": sel.stopped_by,
             "on_demand": sel.on_demand,
             "skipped": len(sel.skipped),
             "refused": len(sel.refused)},
            step_index=orch.step)
        # S30-86: the acting step — the selected origin's
        # stored alternative realized in the fork (the outcome
        # feeding the upgrade-only re-attribution)
        orch._maybe_run_counterfactual(
            plan, position, st, upstream, base, sel)
    except Exception as exc:  # noqa: BLE001 — never blocks
        try:
            orch.journal.emit(
                "series_recovery_error",
                {"error": f"{type(exc).__name__}: "
                          f"{exc_text(exc, 160)}"},
                step_index=orch.step)
        except Exception:  # noqa: BLE001
            pass
