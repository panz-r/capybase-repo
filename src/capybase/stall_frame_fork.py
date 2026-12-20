"""The stall frame fork and its multi-file frame probe (S31-DESIGN3, S31T4).

Moved verbatim from orchestrator.py, whose byte tripwire it was crowding.
The orchestrator keeps a delegating method under each old name.
"""

from __future__ import annotations

from pathlib import Path

from capybase.test_execution import gate_restore, gate_stash


def stall_stage_sides(orch, path):
    """The attributed file's pristine side texts (the probe inputs).

    The merge-index stages first (mid-resolution). AT THE
    PRE-CONTINUE SEAM the conflict is already staged-resolved —
    no :1:/:2:/:3: blobs survive (the v1.1 retest's
    declined_stages find) — so fall back to the REBASE'S OWN REFS:
    HEAD is the upstream (the current side), REBASE_HEAD the
    commit being applied (the replayed side) — the
    production-correct source mid-rebase.
    """
    from capybase import orchestrator as _orch_mod
    try:
        staged = _orch_mod._true_stage_sides(orch.git, path)
        if staged is not None:
            sides, _ = staged
            if ((sides.get("current") or "").strip()
                    and (sides.get("replayed") or "").strip()):
                return sides
    except Exception:  # noqa: BLE001 — fall through to the refs
        pass
    try:
        cur = orch.git.read_blob("HEAD", path)
        rep = orch.git.read_blob("REBASE_HEAD", path)
        if cur is None or rep is None:
            return None
        # RR58-09: RR57-29's exact named disease was alive here —
        # replace-decode minted U+FFFD and the CRLF normalize
        # rewrote bytes; these sides SHIP whole-file through the
        # stall frame's take. Surrogateescape, no normalize (the
        # cells' own domain law).
        return {
            "current": cur.decode("utf-8", "surrogateescape"),
            "replayed": rep.decode("utf-8", "surrogateescape"),
        }
    except Exception:  # noqa: BLE001 — unreadable refs decline
        return None


def stall_attributed_path(orch, result):
    """The SINGLE merged file the failed gate's errors attribute to.

    v1.1 (the live run's find): the journaled gcc diagnostics carry
    no ``error:`` token, so the location parser returns nothing,
    AND the specimen's errors point at a NON-merged downstream
    file (json_object.c's struct errors surface the wrong
    convention merged into json_util.c). Fallback: when nothing
    parses/maps, a step with EXACTLY ONE merged path arms on it —
    the errors are downstream of the single merged file, and the
    feasibility probes are the safety (neither frame clears them
    -> decline). Multi-file or unattributable -> None.
    """
    try:
        # step_scoped: the exactly-one arm COUNTS paths, and the
        # unit-loop channel is cross-step stale — a prior step's
        # path must not break this step's count
        merged_paths = orch._step_merged_paths(
            result, step_scoped=True)
        if not merged_paths:
            return None
        if len(merged_paths) == 1:
            # with ONE merged path there is nothing to
            # disambiguate — a positive attribution could only
            # name this same path, and downstream-error shapes
            # (the specimen) attribute to no merged path at all
            return merged_paths[0]
        from capybase.verification import _parse_cc_error_location
        # the seam's diagnostics first, as the fork's own probes read
        # them: the live lists are the seam's only while every rung
        # before the fork puts its verdict back with its bytes, and a
        # declined reopen's attributed errors described a tree that is
        # gone
        errors = (list(getattr(orch, "_seam_entry_diagnostics", None)
                       or [])
                  or list(getattr(orch, "_last_attributed_merge_errors",
                                  None) or []))
        paths = set()
        for ln in errors:
            stem, _ = _parse_cc_error_location(ln)
            if not stem:
                continue
            p = orch._micro_path_for_stem(merged_paths, stem)
            if p:
                paths.add(p)
        if len(paths) == 1:
            return paths.pop()
    except Exception:  # noqa: BLE001 — attribution is best-effort
        return None
    return None


def _note_failed_restore(orch, path, rel, exc):
    """A restore that could not put a file back is said here, with its
    path: the fork only declines, and the file now holds a pristine
    side's text, or is absent (the indictment waiver's own record)."""
    orch.journal.emit(
        "stall_frame_restore_failed",
        {"path": rel, "error": f"{type(exc).__name__}: {exc}"[:160]},
        step_index=orch.step, path=path)


def stall_multi_frame_probe(orch, result, path, single_probes,
                              entry_errors):
    """S31T4-IMPROVE β2: the multi-file frame probe.

    When neither single-file frame is tree-feasible, the errors
    may implicate NON-merged files whose content must follow the
    frame (the jsonc-0004 shape: json_object.c's struct usage
    follows whichever json_util.c convention governs). For each
    side: write the side's blob (HEAD=current /
    REBASE_HEAD=replayed) for every error-implicated tree file
    (<= 4, excluding the attributed path — it is written by the
    take) plus the frame itself, run the SAME gate, restore all.
    A side whose blob is MISSING for any implicated file declines
    (all-or-nothing: a mixed frame is not a frame). Exactly one
    clean multi-frame is taken DETERMINISTICALLY (staged, the
    micro-CEGIS doctrine); both clean is deferred to a tie wire
    by the caller; neither -> None (the escalation stands).
    """
    try:
        from capybase.verification import _parse_cc_error_location
        # the ENTRY diagnostics (the stalled composition's own
        # errors), snapshotted by the caller BEFORE any probe ran
        errors = list(entry_errors or [])
        repo = Path(orch.git.repo)
        implicated = []
        for ln in errors:
            stem, _ = _parse_cc_error_location(ln)
            if not stem:
                continue
            # locate the tree file for the stem (first match in
            # the tree walk; the loop breaks at the cap below)
            found = None
            for p in (repo.rglob(stem + ".*")):
                rel = p.relative_to(repo).as_posix()
                if rel == path or "/.git/" in rel:
                    continue
                found = rel
                break
            if found and found not in implicated:
                implicated.append(found)
            if len(implicated) >= 4:
                break
        if not implicated:
            return None
    except Exception:  # noqa: BLE001 — detection is best-effort
        return None

    ref_of = {"current": "HEAD", "replayed": "REBASE_HEAD"}
    repo = Path(orch.git.repo)

    def _blobs(side):
        out = {}
        for rel in implicated:
            raw = orch.git.read_blob(ref_of[side], rel)
            if raw is None:
                return None          # all-or-nothing per side
            # RR58-09: the multi-frame blobs ship whole-file —
            # surrogateescape cells, no CRLF rewrite (the disease
            # RR57-29 named, at this seat's own twin).
            out[rel] = raw.decode("utf-8", "surrogateescape")
        return out

    frame_text = {"current": None, "replayed": None}
    sides = orch._stall_stage_sides(path) or {}
    frame_text["current"] = sides.get("current") or ""
    frame_text["replayed"] = sides.get("replayed") or ""

    snapshots = {}
    try:
        for rel in implicated + [path]:
            # RR58-09 (the stall snapshot sibling): disk-truth
            # bytes via surrogateescape — replace-decode here
            # minted U+FFFD into the forensic artifact.
            snapshots[rel] = (repo / rel).read_bytes().decode(
                "utf-8", "surrogateescape")
    except OSError:
        return None

    def _write_bytes(rel, text):
        # RR58-09's cells go back as they came: these texts were
        # read as bytes through surrogateescape, and a strict
        # encoder truncated the file it could not encode and raised
        # before any restore ran (nlohmann-json-history-0027: the
        # stem "json" of an error in include/nlohmann/json.hpp
        # matched doc/json.gif).
        # The write is the backend's (tmp + os.replace), as every
        # landing's is: a failed one leaves the file standing, where
        # the in-place write truncated it before the write failed.
        orch.git.write_worktree_file(
            rel, text.encode("utf-8", "surrogateescape"))

    def _write_all(texts):
        for rel, text in texts.items():
            _write_bytes(rel, text)

    def _restore_all():
        for rel, text in snapshots.items():
            try:
                _write_bytes(rel, text)
            except OSError as exc:
                _note_failed_restore(orch, path, rel, exc)

    import time as _mp_t
    multi = {}
    for side in ("current", "replayed"):
        blobs = _blobs(side)
        if blobs is None:
            multi[side] = None               # declined side
            continue
        texts = dict(blobs)
        texts[path] = frame_text[side]
        _t0 = _mp_t.monotonic()
        try:
            _write_all(texts)
            # RR-F-04: read-only probe — no staging of the probed
            # multi-frame (the take re-gates with staging).
            ok = bool(orch._micro_re_gate(result, stage=False))
        except Exception:  # noqa: BLE001 — not-proven
            ok = False
        # whatever happened above, the tree is the session's again
        _restore_all()
        multi[side] = ok
        orch.journal.emit(
            "stall_frame_probe",
            {"side": side, "passed": ok, "multi": True,
             "files": implicated,
             "duration_s": round(_mp_t.monotonic() - _t0, 1)},
            step_index=orch.step, path=path)

    clean = [s for s, ok in multi.items() if ok]
    if len(clean) == 1:
        side = clean[0]
        texts = dict(_blobs(side))
        texts[path] = frame_text[side]
        if getattr(orch, "_micro_patched_paths", None) is None:
            orch._micro_patched_paths = []
        # RR-F-04: track exactly what the take ADDS — on a failed
        # re-gate remove only those (a pre-existing entry belongs
        # to its own writer).
        _added = [p for p in implicated + [path]
                  if p not in orch._micro_patched_paths]
        orch._micro_patched_paths.extend(_added)
        try:
            # The writes are inside the try with the gate: one that
            # failed half-way raised out of the fork with the files
            # written before it holding the frame and every entry
            # left behind.
            _write_all(texts)
            ok = bool(orch._micro_re_gate(result))
        except Exception:  # noqa: BLE001
            ok = False
        if ok:
            orch.journal.emit(
                "stall_coherence_decision",
                {"phase": "multi_deterministic",
                 "outcome": f"frame_{side}", "files": implicated,
                 **{f"{k}_single": v for k, v in
                    single_probes.items()}},
                step_index=orch.step, path=path)
            return True
        _restore_all()
        for _p in _added:
            if _p in orch._micro_patched_paths:
                orch._micro_patched_paths.remove(_p)
        orch.journal.emit(
            "stall_coherence_decision",
            {"phase": "multi_deterministic", "outcome":
             "regate_failed", "files": implicated},
            step_index=orch.step, path=path)
        return False
    if len(clean) == 2:
        # both multi-frames clean: the tie wire is NOT wired at
        # the multi level yet (v1 registers the shape; the caller
        # labels its own outcome) — decline, escalate.
        orch.journal.emit(
            "stall_coherence_decision",
            {"phase": "multi_tie", "outcome": "deferred",
             "files": implicated},
            step_index=orch.step, path=path)
        return "multi_tie"
    return None


def try_stall_frame_fork(orch, result) -> bool:
    """S31-DESIGN3 (T1-T3): the stall frame fork.

    At the compiler-authority seam, the rungs before it having
    declined — micro-CEGIS, the causal repair, the side-take reopen
    and the context-fault round — TWO pristine-side feasibility
    probes decide: write the side's whole stage file, run the SAME gate,
    restore. Exactly one clean frame is taken DETERMINISTICALLY;
    BOTH clean is the semantic tie and only there does ONE
    SystemOne choice question arbitrate which frame governs (the
    empty_side lesson generalized: the gate decides feasibility,
    the model decides intent, the escalation bounds everything).

    THE CONTRACT: True only when the same gate genuinely passes on
    the taken frame (the probe already proved it; the take re-gates
    via the micro-CEGIS staging doctrine so ``rebase --continue``
    commits the taken frame). Every decline (neither feasible,
    abstention, endpoint down, multi-file attribution, unreadable
    stages) returns False and the honest escalation fires
    byte-identically. The probes restore the buffer around every
    write; an infra-errored probe reads as NOT-PROVEN.
    """

    def _decline(outcome: str, _path=None) -> bool:
        # the live run's find: the early gates declined SILENTLY —
        # three stalls, zero events, no way to tell why. Every
        # decline now names itself (the path rides the event
        # wherever the decline site knows it).
        orch.journal.emit(
            "stall_coherence_decision",
            {"phase": "gate", "outcome": outcome},
            step_index=orch.step, path=_path)
        return False

    path = orch._stall_attributed_path(result)
    if path is None:
        return _decline("declined_attribution")
    latch = getattr(orch, "_stall_frame_used", None)
    if latch is None:
        latch = orch._stall_frame_used = set()
    key = (orch.step, path)
    if key in latch:
        return _decline("declined_latch", path)
    latch.add(key)
    # R33-F1: a consult DECISION rides this buffer (the intent seat
    # asked and chose — keep the deterministic landing, or take the
    # rewrite). The frame take would overwrite it on build-failure
    # probe evidence this corpus has repeatedly shown unreliable in
    # environmentally broken trees (duckdb-0143: the consult
    # endorsed the landing, environmental breakage failed its
    # builds, the take shipped the OTHER side — the endorsement
    # overriden by a probe). The endorsed buffer's failure is the
    # verdict chain's to judge (the S28-244 UNVERIFIED relabel, the
    # escalation), never a wholesale side-swap's.
    # RR31-32: the endorsement is PATH-keyed (matching the
    # question latch's session scope) — the step-keyed record
    # could never block a later step's fork while the spent
    # question latch guaranteed no re-ask: the fork side-swapped a
    # decision the seat could never re-make.
    if path in getattr(orch, "_intent_consult_decided", set()):
        return _decline("declined_intent_consult_decided", path)

    sides = orch._stall_stage_sides(path)
    if not sides:
        return _decline("declined_stages", path)
    cur_text = sides.get("current") or ""
    rep_text = sides.get("replayed") or ""
    if not cur_text.strip() or not rep_text.strip():
        return _decline("declined_empty_side", path)
    # step_scoped: the evidence COUNTS the step's merged paths, and the
    # unit-loop channel is cross-step stale (the attribution arm's law)
    merged_paths = orch._step_merged_paths(result, step_scoped=True)
    file_p = Path(orch.git.repo) / path
    try:
        # RR59-04: the substrate snapshot feeds _restore — disk
        # truth, or the decline hands the escalation a minted
        # tree under the byte-identical claim.
        snapshot = file_p.read_bytes().decode(
            "utf-8", "surrogateescape")
    except OSError:
        return _decline("declined_unreadable_buffer", path)
    # S31-IMPROVE-R + R4: the SEAM-LEVEL entry diagnostics (the
    # composition that stalled), captured once before ANY repair
    # attempt — downstream re-gates (the context-fault round's own
    # gate included) overwrite the stash with their intermediate
    # trees' errors, and the multi-probe must never implicate
    # files from those.
    _entry_errors = list(
        getattr(orch, "_seam_entry_diagnostics", None) or [])
    if not _entry_errors:
        _entry_errors = list(
            getattr(orch, "_last_attributed_merge_errors", None) or [])

    def _write_and_gate(text: str, *, stage: bool = True) -> bool:
        # RR59-04: the probe writes a SIDE's whole file — the
        # carrier sides (latin-1, CRLF) strict-raise here (the
        # R66-IC1 crash posture) and a partial write escapes the
        # restore; bytes round-trip exactly.
        try:
            # the backend's atomic write (tmp + os.replace): a failed
            # one leaves the buffer standing
            orch.git.write_worktree_file(
                path, text.encode("utf-8", "surrogateescape"))
        except OSError:
            # A write that failed judged nothing: the frame is not
            # proven feasible, and the caller's restore puts the
            # buffer back. Raised, it left a truncated file standing
            # and ended the fork before the other side was probed.
            return False
        try:
            # RR-F-04: the probes pass stage=False — a passing probe
            # is feasibility evidence ONLY and must not git-add the
            # probed text (the restore fixes the worktree, not the
            # index); the take keeps the staging doctrine.
            return bool(orch._micro_re_gate(result, stage=stage))
        except Exception:  # noqa: BLE001 — a broken gate is not-proven
            return False

    def _restore():
        try:
            # RR59-04: the restore's byte-identity claim — the
            # snapshot's own encode domain, exact bytes back.
            orch.git.write_worktree_file(
                path, snapshot.encode("utf-8", "surrogateescape"))
        except OSError as exc:
            _note_failed_restore(orch, path, path, exc)

    # What the gate said about the pre-fork buffer. The probes re-gate
    # on a side's whole file, and a passing one clears the gate's
    # stashes; the reason of an escalation is composed from them once
    # the fork has returned. A fork that takes nothing puts that buffer
    # back, and the gate's verdict on it goes back with it
    # (sqlite-history-0034: a build error attributed to a merged file
    # escalated as "UNATTRIBUTED errors" after both frames had probed
    # clean and the seat declined).
    _gate_stash_entry = gate_stash(orch)

    def _restore_gate() -> None:
        gate_restore(orch, _gate_stash_entry)

    # T1: the feasibility probes — both sides, both restored; the
    # pair is journaled at EVERY armed stall (the split census).
    import time as _st_t
    probes: dict[str, bool] = {}
    for side, text in (("current", cur_text), ("replayed", rep_text)):
        _t0 = _st_t.monotonic()
        ok = _write_and_gate(text, stage=False)
        _restore()
        probes[side] = ok
        orch.journal.emit(
            "stall_frame_probe",
            {"side": side, "passed": ok,
             "duration_s": round(_st_t.monotonic() - _t0, 1)},
            step_index=orch.step, path=path)

    def _evidence() -> dict:
        _n = lambda t: {" ".join(l.split())
                        for l in (t or "").splitlines() if l.strip()}
        cur_l, rep_l = _n(cur_text), _n(rep_text)
        era = ((getattr(orch, "_step_file_era", None) or {})
               .get(path))
        obls = None
        try:
            units = (getattr(result, "units_by_path", {})
                     or {}).get(path) or []
            if units:
                obls = orch._future_obligations_for(units[0])
        except Exception:  # noqa: BLE001 — advisory
            obls = None
        subject = ""
        try:
            # the stopped rebase's message, resolved through the
            # backend: in a linked worktree `.git` is a pointer file
            # and the joined path is never one
            for _ln in (orch.git._read_rebase_ref("message") or ""
                        ).splitlines():
                if _ln.strip():
                    subject = _ln.strip()[:120]
                    break
        except Exception:  # noqa: BLE001 — advisory
            subject = ""
        return {
            "cur_lines": len(cur_text.splitlines()),
            "rep_lines": len(rep_text.splitlines()),
            "uniq_cur": len(cur_l - rep_l),
            "uniq_rep": len(rep_l - cur_l),
            "regions": len((getattr(result, "units_by_path", {})
                            or {}).get(path) or []),
            "other_files": max(0, len(merged_paths) - 1),
            "era": era, "obls": obls, "subject": subject,
        }

    def _take(side: str) -> bool:
        """Write the frame + re-gate (the micro-CEGIS staging
        doctrine: the taken path joins _micro_patched_paths so the
        continue commits IT); restore on any failure."""
        text = cur_text if side == "current" else rep_text
        if getattr(orch, "_micro_patched_paths", None) is None:
            orch._micro_patched_paths = []
        orch._micro_patched_paths.append(path)
        if not _write_and_gate(text):
            _restore()
            # RR-F-04: the failed take's entry is stale — remove it
            # or a later seam's staged re-gate ships the restore-
            # reverted buffer.
            if path in orch._micro_patched_paths:
                orch._micro_patched_paths.remove(path)
            _restore_gate()
            return False
        return True

    # T2: the deterministic path — exactly one clean frame.
    if probes["current"] != probes["replayed"]:
        side = ("current" if probes["current"] else "replayed")
        if _take(side):
            orch.journal.emit(
                "stall_coherence_decision",
                {"phase": "deterministic",
                 "outcome": f"frame_{side}", **probes},
                step_index=orch.step, path=path)
            return True
        orch.journal.emit(
            "stall_coherence_decision",
            {"phase": "deterministic", "outcome": "regate_failed",
             **probes},
            step_index=orch.step, path=path)
        return False

    # Neither feasible at the single-file level: THE MULTI-FILE
    # FRAME PROBE (S31T4-IMPROVE β2, the jsonc-0004 conversion's
    # home): the errors may implicate NON-merged tree files whose
    # content must follow the frame (json_object.c's struct usage
    # follows whichever json_util.c convention governs). Probe
    # again writing the side's blobs (HEAD/REBASE_HEAD) for the
    # error-implicated files TOO; all-or-nothing per side (a
    # missing blob declines that side — a mixed frame is not a
    # frame).
    if not (probes["current"] and probes["replayed"]):
        multi = orch._stall_multi_frame_probe(
            result, path, probes, _entry_errors)
        if multi is True:
            return True
        if multi is False:
            _restore_gate()
            return False           # regate-failed (journaled inside)
        if multi == "multi_tie":
            orch.journal.emit(
                "stall_coherence_decision",
                {"phase": "probe", "outcome": "multi_tie_deferred",
                 **probes},
                step_index=orch.step, path=path)
            _restore_gate()
            return False
        orch.journal.emit(
            "stall_coherence_decision",
            {"phase": "probe", "outcome": "neither_feasible",
             **probes},
            step_index=orch.step, path=path)
        _restore_gate()
        return False

    # T3: the tie wire — BOTH frames probed clean; the build cannot
    # choose; the choice is intent.
    ev = _evidence()
    cur_opt = orch._STALL_FRAME_CURRENT
    rep_opt = orch._STALL_FRAME_REPLAYED
    chosen = None
    wire_error = None
    question = None
    try:
        from capybase.decisions import DecisionQuestion, ask_question
        state = [
            "fork: a merged file failed its build after the repair "
            "loop could not clear it; both sides' whole files "
            "build clean against this tree",
            f"file: {path}; conflict regions: {ev['regions']}",
            "sides: the replayed side is the commit being applied "
            "(the work the rebase is replaying); the current side "
            "is the upstream target it is being applied onto",
            f"the current frame: {ev['cur_lines']} lines, build "
            f"probed clean; the replayed frame: {ev['rep_lines']} "
            f"lines, build probed clean",
            f"taking current keeps {ev['uniq_cur']} lines only "
            f"current's file has and drops {ev['uniq_rep']} lines "
            f"only replayed's file has; taking replayed is the "
            f"mirror",
            f"this step also merged {ev['other_files']} other files",
        ]
        if ev["era"]:
            _e = ev["era"]
            state.append(
                f"era vote (file-level): winner={_e.get('vote')}; "
                f"current-era hits {_e.get('cur_hits')}, "
                f"replayed-era hits {_e.get('rep_hits')}; current "
                f"churn {_e.get('cur_churn')} lines, replayed "
                f"churn {_e.get('rep_churn')} lines")
        else:
            state.append(
                "era vote (file-level): none (no decisive era "
                "signal)")
        _req = (ev["obls"].required_symbols
                if ev["obls"] is not None else set())
        if _req:
            _names = ", ".join(sorted(_req))
            _shown = _names[:120]
            state.append(
                "future obligations naming symbols in this file: "
                f"{len(_req)} ({_shown}"
                + ("…" if _shown != _names else "") + ")")
        else:
            state.append(
                "future obligations naming symbols in this file: 0")
        if ev["subject"]:
            state.append(
                "applied commit subject: " + ev["subject"]
                + orch._subject_note(ev["subject"], path))
        question = DecisionQuestion(
            text=(
                "A rebase's merged file failed its build and the "
                "repair loop could not clear it. Both sides' whole "
                "files build clean individually — the build cannot "
                "choose between them; the choice is intent. Choose "
                "which side's whole file governs this file. Judge "
                "from the state: what each frame keeps and drops, "
                "the era evidence, whether later work depends on "
                "either frame's content, the applied commit's "
                "stated intent, and what else this step merged. If "
                "the right resolution requires genuinely merging "
                "the two sides' changes rather than taking either "
                "whole file, answer NONE_OF_THE_ABOVE — a merge is "
                "not expressible at this fork; the human owns it."),
            options=[cur_opt, rep_opt],
            criteria_descriptions={
                cur_opt: (
                    f"Write the current side's whole file "
                    f"({ev['cur_lines']} lines) as this file's "
                    f"resolution — every change the applied commit "
                    f"made to this file ({ev['uniq_rep']} unique "
                    f"lines) is dropped. This frame's build was "
                    f"probed clean moments ago; the same gate "
                    f"re-judges immediately after the take; on any "
                    f"failure the pre-fork buffer is restored and "
                    f"the conflict escalates to the human exactly "
                    f"as now."),
                rep_opt: (
                    f"Write the replayed side's whole file "
                    f"({ev['rep_lines']} lines) as this file's "
                    f"resolution — every change the upstream target "
                    f"made to this file ({ev['uniq_cur']} unique "
                    f"lines) is dropped. This frame's build was "
                    f"probed clean moments ago; the same gate "
                    f"re-judges immediately after the take; on any "
                    f"failure the pre-fork buffer is restored and "
                    f"the conflict escalates to the human exactly "
                    f"as now."),
            },
            context=state,
            allow_none=True,
            key="stall_frame_fork",
        )
        client = getattr(orch, "_decision_client", None)
        out = ask_question(client, question, unit_key=f"{path}:stall")
        if (out is not None and out.ok and out.answer is not None
                and out.answer.choice in question.allowed_answers()):
            chosen = out.answer.choice
            # RR56-07: taking a whole frame is DESTRUCTIVE (every
            # line unique to the other side's commit is dropped),
            # so the tie wire runs Seat A's abstention guard like
            # every decision seat — a near-tie (50.1%/49.9%) or a
            # corrupt (nan) distribution declines to the human
            # escalation instead of executing the take on a coin
            # flip. Unmeasured (no probabilities) keeps the
            # choice-governs law, boundary_margin_ok's own rule.
            from capybase.decision_seats import boundary_margin_ok
            _sf_probs = getattr(out.answer, "probabilities", None)
            if not boundary_margin_ok(_sf_probs, chosen_key=chosen):
                wire_error = "probability_margin_declined"
                chosen = None
        elif out is not None:
            wire_error = out.error or "malformed_answer"
    except Exception as _sf:  # noqa: BLE001 — never break the skip
        wire_error = f"{type(_sf).__name__}"

    _common = {
        "phase": "tie", **probes,
        "uniq_cur": ev["uniq_cur"], "uniq_rep": ev["uniq_rep"],
        "era_vote": (ev["era"] or {}).get("vote"),
        "obligations": (len(ev["obls"].required_symbols)
                        if ev["obls"] is not None else 0),
        "commit_subject": ev["subject"],
    }
    if chosen == cur_opt:
        if _take("current"):
            orch.journal.emit(
                "stall_coherence_decision",
                {"outcome": "frame_current", "chosen": chosen,
                 **_common},
                step_index=orch.step, path=path)
            return True
        orch.journal.emit(
            "stall_coherence_decision",
            {"outcome": "frame_current", "chosen": chosen,
             "regate_failed": True, **_common},
            step_index=orch.step, path=path)
        return False
    if chosen == rep_opt:
        if _take("replayed"):
            orch.journal.emit(
                "stall_coherence_decision",
                {"outcome": "frame_replayed", "chosen": chosen,
                 **_common},
                step_index=orch.step, path=path)
            return True
        orch.journal.emit(
            "stall_coherence_decision",
            {"outcome": "frame_replayed", "chosen": chosen,
             "regate_failed": True, **_common},
            step_index=orch.step, path=path)
        return False
    orch.journal.emit(
        "stall_coherence_decision",
        {"outcome": ("abstained" if chosen else "unavailable"),
         "chosen": chosen, "wire_error": wire_error, **_common},
        step_index=orch.step, path=path)
    _restore_gate()
    return False
