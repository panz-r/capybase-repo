"""The landing gate of the two whole-commit landings (S30-183).

Moved verbatim from orchestrator.py, whose byte tripwire it was crowding.
The orchestrator keeps a delegating method under the old name.
"""

from __future__ import annotations

import shutil
from pathlib import Path

from capybase.test_execution import gate_restore, gate_stash
from capybase.unit_outcomes import StepResult



def transport_landing_gate(orch, snap, written_paths) -> tuple[str, str]:
    """S30-183: THE LANDING GATE — one shared gate for the two
    whole-commit landings (the patch-map transport and the replay
    planner), judged BEFORE `git add` + `rebase --continue` commit
    the landing.

    duckdb-0124 (S30-182): the transport landed an incoherent tree
    (a cross-file redefinition the textual eligibility could not
    see), the step returned continued at the rescue site, and the
    resolution cascade NEVER RAN — the causal-repair loop spent the
    model budget patching diagnostics of a tree no model had made.
    The bar here is INTRODUCED REGRESSIONS ONLY (the user's scope
    choice): `_run_tests` with its default causal delta (detached
    HEAD baseline vs the landed worktree, by diagnostic family) is
    the judge — a landing that changed nothing in an era-dead tree
    still lands (the resolver could not win that either); a landing
    that made the tree WORSE reverts to the snapshot and defers to
    the resolver. Absence of a gate, infra signatures, timeouts and
    unknown verdicts all abstain to LAND (fail-open, never a gate
    on availability).

    Returns (verdict, note): verdict in {pass, unavailable, abstained,
    revert} — the SEAT emits its family-prefixed event and falls through
    on "abstained" and on "revert". The revert itself happens here
    (shared mechanics):
    restore_unmerged(snap) plus undo of any worktree writes on
    paths that were never conflicted."""
    cmd = getattr(orch.config.tests, "pre_continue", None)
    if not cmd or not str(cmd).strip():
        return "unavailable", "no pre_continue command"
    if snap is None:
        return "unavailable", "no unmerged snapshot"
    # launchability pre-check: a command whose argv0 cannot even
    # launch (not on PATH / not an executable file) is an
    # AVAILABILITY failure, not a judgment — the between-steps gate
    # would fail this repo identically on every step, so reverting
    # landings against it would burn every transport for nothing
    # (found live: a not-found command reaches _run_tests as an
    # unknown-verdict rc=-1 run whose causal path still lands on
    # False).
    _argv0 = str(cmd).split(None, 1)[0]
    _launchable = (
        (shutil.which(_argv0) is not None)
        if "/" not in _argv0
        else (Path(_argv0).is_file()
              or Path(orch.git.repo, _argv0).is_file()))
    if not _launchable:
        return "unavailable", f"command not launchable: {_argv0}"
    # the synthetic result is proven-safe by production precedent:
    # the between-steps gate already runs on the (units-less)
    # rescue StepResult — attribution simply has nothing to map.
    synth = StepResult(step_index=orch.step)
    # the gate's CANDIDATE_REGRESSION arm stashes a whole _last_*
    # family for the repair loop; the synthetic run must not leak
    # any of it into the next between-steps decision. The verdict is
    # taken and put back whole (gate_stash, which names the family): a
    # landing that once put back only part of it left the rest — the
    # gate's error lines and its reason — describing its own gate.
    _stash = gate_stash(orch)
    try:
        ok = orch._run_tests("pre_continue", synth)
        # judged-regression capture, INSIDE the try (the finally
        # restores the pre-gate stash): the CANDIDATE_REGRESSION
        # arm — and only it — sets both the delta and the
        # indictment. A required gate's unknown-verdict escalation
        # (the `false` shape) is policy, not judgment: reverting on
        # it would burn every landing in a flaky-gated repo and
        # escalate anyway at the between-steps gate.
        _fresh_delta = getattr(orch, "_last_causal_delta", None)
        _fresh_indict = getattr(
            orch, "_last_tests_compiler_indictment", False)
    finally:
        gate_restore(orch, _stash)
    if ok:
        return "pass", ""
    if not (_fresh_delta is not None and _fresh_indict):
        # not a JUDGED introduced regression — the between-steps
        # gate owns this verdict's policy
        return "abstained", "gate not ok but no judged regression"
    restored = orch.git.restore_unmerged(snap)
    for p in written_paths or []:
        if p in snap:
            continue
        # a landing write on a path that was never conflicted:
        # tracked -> back to HEAD; brand-new -> remove
        try:
            orch.git._run_ok(["checkout", "HEAD", "--", p],
                             what=f"landing revert {p}")
        except Exception:  # noqa: BLE001 — best-effort undo
            try:
                Path(orch.git.repo, p).unlink()
            except OSError:
                pass
    if not restored:
        orch._shadow_emit(
            "patch_map_error",
            {"stage": "landing_revert_failed",
             "paths": sorted(snap)}, orch.step)
        return "revert", "restore_mismatch"
    return "revert", ""
