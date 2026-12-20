"""Interactive resolution (RF-811): interactive_resolve, the menus, paste, edit-file, staging, manual resolution — plus the stdin/toml helpers.

Moved VERBATIM from orchestrator.py (byte-identical
method bodies; the 2,000,000-byte tracked-file cap forced the
split). Extraction only — no behavior change. The methods stay
real methods on Orchestrator through inheritance, so instance
overrides and getsource(Orchestrator, name) keep working (the
jury_pipeline pattern, 25f3186e).
"""

from __future__ import annotations

from capybase.config import Config
from capybase.conflict_model import (
    CandidateResolution, ConflictUnit,
    SIDE_LABEL_BASE, SIDE_LABEL_CURRENT_UPSTREAM, SIDE_LABEL_REPLAYED)
from capybase.marker_sides import _resolved_buffer
from capybase.unit_outcomes import StepResult, UnitOutcome
from pathlib import Path

class InteractiveMixin:
    def interactive_resolve(self, result: StepResult) -> StepResult:
        """On escalation, present the unresolvable conflicts to the human for an
        interactive decision, then continue the rebase.

        Offered per unit: (1) paste a resolution, (2) edit the file directly,
        (3) skip the unit (leave it unmerged), (4) abort the rebase. After all
        units resolve, continue the rebase and loop for further stops; the
        continuation's own gates judge the result (RR29-78 honesty note:
        there is no inline whole-file + test re-gate here — pasted
        resolutions are validated AT PASTE TIME through
        _apply_manual_resolution, direct edits are deliberately staged
        unvalidated (the human owns the content; a broken edit fails
        loudly at the downstream pick), and skipped units hold the path
        unmerged via the RR29-66 stage refusal). If the human
        skips/aborts, return the (still-escalated) result so the
        caller's abort logic runs.

        Only meaningful when a rebase is in progress and a human is present; the
        caller guards on TTY/``interactive`` before invoking this.
        """
        self.out(
            "\n! capybase could not auto-resolve the conflict(s) below.\n"
            "  Review the context, then choose how to proceed.\n"
            + self._bundle_note()
        )
        # Decide which units to present. The escalation's own ``units_by_path``
        # (carried from _resolve_step) is authoritative when present: for a
        # WHOLE-FILE-VALIDATION failure the worktree is already marker-free
        # (Phase 1 wrote the resolved buffer before Phase 2 validated it), so
        # re-gathering from the worktree finds NO markers and NO units — bailing
        # the human out of the very fallback meant to help them. Prefer the
        # escalation's units; only re-gather when they're absent (a pre-extraction
        # escalation, or the user re-running ``run`` on a stopped rebase).
        units_by_path = result.units_by_path
        whole_file_failure = bool(
            result.reason and "whole-file" in result.reason
        )
        if not units_by_path:
            gathered = self._gather_step()
            if gathered.escalated or not gathered.units_by_path:
                self.out("  (no resolvable units to present interactively)")
                self.journal.emit(
                    "interactive_bail",
                    {
                        "why": "no resolvable units",
                        "gathered_escalated": gathered.escalated,
                        "gathered_units": list(gathered.units_by_path),
                    },
                    step_index=self.step,
                )
                return result
            units_by_path = gathered.units_by_path

        aborted = False
        resolved_paths: list[str] = []
        for path, units in units_by_path.items():
            if aborted:
                break
            # A whole-file failure (cross-unit error after splice) is best handled
            # by editing the whole file directly — the per-unit splice menu can't
            # fix a combination error. BUT the worktree currently holds the
            # MODEL'S BROKEN SPLICE (marker-free, written by Phase 1 before Phase
            # 2 validated) — so edit mode must first RESTORE the raw conflict
            # markers, letting the human resolve the real conflict from scratch
            # rather than repair an already-broken resolution. Lead with the
            # file-edit path; paste/skip/abort remain as fallback.
            raw_conflict = units[0].original_worktree_text if units else None
            if whole_file_failure:
                self.out(
                    f"\n  {path}: the individual resolutions are valid, but their "
                    f"combination fails whole-file validation:\n    "
                    + (result.reason or "").replace("\n", "\n    ")
                )
                self.out(
                    "  The fastest fix is to edit the file directly (option 2): "
                    "capybase will restore the raw conflict markers and you "
                    "resolve it fresh."
                )
            # Show the model's best attempt + the failure for this path (from the
            # original escalation's outcomes) so the human sees what was tried.
            prior = [o for o in result.outcomes if o.unit.path == path]
            accepted: list[tuple[ConflictUnit, CandidateResolution]] = []
            # RR29-70: a direct-edit success CONSUMES the path's
            # units — the re-offer loop's inner break alone fell
            # through to the outer per-unit loop, presenting the
            # next unit from STALE sides against a worktree that no
            # longer held its markers; a later paste then spliced
            # from the stale original and silently overwrote the
            # staged direct-edit resolution.
            file_consumed = False
            for unit in units:
                self.out(self._render_unit_interactive(unit, prior))
                choice = self._interactive_menu(unit)
                if choice == "abort":
                    aborted = True
                    break
                if choice == "skip":
                    self.out(f"  skipped {unit.unit_id} (left unmerged)")
                    self.journal.emit(
                        "interactive_unit_skipped",
                        {"unit": unit.unit_id, "path": path},
                        step_index=self.step, path=path,
                        unit_id=unit.unit_id,
                    )
                    continue
                if choice == "paste":
                    outcome = self._interactive_paste(unit)
                    if outcome.accepted is None:
                        self.out("  paste was rejected; re-offering this unit")
                        # Re-present the same unit until resolved/skipped/aborted.
                        # Simplest correct loop: re-run the menu inline.
                        while True:
                            choice2 = self._interactive_menu(unit)
                            if choice2 == "abort":
                                aborted = True
                                break
                            if choice2 == "skip":
                                # the same skip the first menu journals:
                                # a unit left unmerged through the
                                # re-offer — the path that exists for
                                # the human whose paste was refused —
                                # must reach the census like any other
                                self.out(
                                    f"  skipped {unit.unit_id} "
                                    "(left unmerged)")
                                self.journal.emit(
                                    "interactive_unit_skipped",
                                    {"unit": unit.unit_id, "path": path},
                                    step_index=self.step, path=path,
                                    unit_id=unit.unit_id,
                                )
                                break
                            if choice2 == "edit":
                                if self._interactive_edit_file(
                                    path, restore_conflict=(
                                        raw_conflict if whole_file_failure else None
                                    )
                                ):
                                    # File fully resolved by direct edit; stage it
                                    # and move to the next file (units consumed).
                                    self._stage_after_edit(path, result)
                                    accepted = []  # don't double-splice
                                    file_consumed = True
                                    resolved_paths.append(path)
                                    break
                                continue
                            if choice2 == "paste":
                                o2 = self._interactive_paste(unit)
                                if o2.accepted is not None:
                                    accepted.append((unit, o2.accepted))
                                    break
                                self.out("  paste rejected again; re-offering")
                                continue
                            break
                        if aborted or file_consumed:
                            break
                        continue
                    accepted.append((unit, outcome.accepted))
                elif choice == "edit":
                    # On a whole-file failure, restore the raw conflict markers
                    # so the human resolves the real conflict (not the model's
                    # broken splice). On a plain escalation the markers are
                    # already in the worktree, so no restore is needed.
                    restore = raw_conflict if whole_file_failure else None
                    if self._interactive_edit_file(path, restore_conflict=restore):
                        self._stage_after_edit(path, result)
                        accepted = []  # file resolved wholesale by direct edit
                        resolved_paths.append(path)
                        break  # next file
                    else:
                        # the edit's give-up arm (its re-prompt cap hit, the
                        # markers still there): the unit is left unmerged
                        # and the loop moves on — a skip, in the census too
                        self.journal.emit(
                            "interactive_unit_skipped",
                            {"unit": unit.unit_id, "path": path,
                             "reason": "direct edit gave up: markers remained"},
                            step_index=self.step, path=path,
                            unit_id=unit.unit_id,
                        )
            if aborted or not accepted:
                continue
            # Batch-splice + stage the paste-mode resolutions (mirrors manual()).
            original = accepted[0][0].original_worktree_text
            buffer = _resolved_buffer(original, accepted)
            self._write_and_stage(path, buffer, result, accepted=accepted)
            resolved_paths.append(path)

        if aborted:
            self.out("  aborting rebase as requested")
            self.git.abort_rebase()
            result.escalated = True
            result.reason = result.reason or "aborted by user in interactive fallback"
            return result

        # If any units were skipped, the rebase can't continue cleanly.
        if self.git.has_unmerged_paths():
            self.out(
                "  some units were skipped — rebase left stopped. "
                "Resolve them with git, then `git rebase --continue`."
            )
            result.escalated = True
            result.reason = "interactive fallback: some units skipped"
            return result

        # All units resolved: run the test gate, then continue the rebase. Loop
        # back into run() for further stops so a multi-conflict rebase proceeds.
        self.out("  " + self._ok("✓ conflict(s) resolved interactively; continuing rebase"))
        result.escalated = False
        result.reason = None
        self.journal.emit(
            # The whole fallback's OWN event name: the per-unit and
            # per-file emitters keep `interactive_resolved` (and their
            # own payload shapes), and a reader of that event — or the
            # first census reading it — no longer trips on this
            # run-level shape. The payload is the RESOLVED paths — the
            # files the human settled this run (the old payload carried
            # the loop's LAST key under a dead `if not aborted` guard:
            # an aborted run returns long before this emit).
            "interactive_fallback_resolved",
            {"paths": resolved_paths, "step": self.step},
            step_index=self.step,
        )
        return self.run()

    def _render_unit_interactive(
        self, unit: ConflictUnit, prior_outcomes: list[UnitOutcome]
    ) -> str:
        """Rich context for the interactive menu: the three sides (truncated for
        huge units) + the model's best attempt + why it failed.

        Color (when enabled via ``self.style``) is applied to the structural
        elements — the unit header, side headers, the side-analysis line, and
        failure markers — NOT to the conflict-side *content* itself, so the body
        text stays readable and substring assertions on it hold. Color is a
        passthrough when disabled (default), so this output is byte-identical to
        the un-colored baseline unless color is explicitly turned on.
        """
        from capybase.color import BOLD, CYAN, DIM, MAGENTA, RED, YELLOW

        s = self.style
        lines = [
            s(f"\n=== {unit.unit_id} ({unit.path}, {unit.conflict_type}) ===", BOLD)
        ]
        # Side classification (modify/delete disambiguation): annotate each side
        # header with what it DID (DELETED/ADDED/MODIFIED/unchanged) so a side
        # that's empty because it deleted base content isn't read as "absent".
        # Reads the merge_intent.direction result stashed at extraction.
        md = unit.structural_metadata.get("merge_direction") or {}
        prov = unit.structural_metadata.get("provenance") or {}
        # Per-side header color: BASE dim (reference), CURRENT cyan, REPLAYED magenta.
        side_header_color = {None: DIM, "current": CYAN, "replayed": MAGENTA}
        for label, side, key in (
            (SIDE_LABEL_BASE + " (common ancestor)", unit.base.text, None),
            (SIDE_LABEL_CURRENT_UPSTREAM, unit.current.text, "current"),
            (SIDE_LABEL_REPLAYED, unit.replayed.text, "replayed"),
        ):
            ann = self._side_annotation(md, prov, key) if key else ""
            n = side.count("\n") + 1
            header_color = side_header_color[key]
            if n > 30:
                lines.append(s(f"-- {label} ({n} lines; first 30 shown)", header_color)
                             + f"{ann}" + s(" --", header_color))
                lines.append("\n".join(side.split("\n")[:30]))
                lines.append(s("... (truncated; see review bundle for full)", DIM))
            else:
                lines.append(s(f"-- {label} --", header_color) + f"{ann}")
                lines.append(side)
        # One-line side-analysis summary (e.g. "modify/delete: ... DELETED this
        # block") so the conflict shape is explicit, not inferred from the text.
        summary = md.get("summary")
        if summary:
            lines.append(s(f"-- side analysis: {summary} --", YELLOW))
        # The model's best attempt + failure, if the escalation carried it.
        if prior_outcomes:
            o = prior_outcomes[0]
            if o.attempts:
                best = o.attempts[-1]
                lines.append(s("-- model's last attempt --", DIM))
                at = best.resolved_text
                if at.count("\n") > 30:
                    lines.append("\n".join(at.split("\n")[:30]))
                    lines.append(s("... (truncated)", DIM))
                else:
                    lines.append(at)
            if o.validation and o.validation.hard_failures:
                lines.append(s("-- why it failed --", RED))
                for hf in o.validation.hard_failures[:5]:
                    lines.append(f"  {s(f'[{hf.validator}]', RED)} {hf.message}")
        return "\n".join(lines)

    def _side_annotation(
        self, md: dict, prov: dict, key: str | None
    ) -> str:
        """A short `` — DELETED (introduced by <commit>)`` tag for a side header.

        ``md`` is the unit's ``merge_direction`` metadata, ``prov`` its
        ``provenance`` metadata, ``key`` the side (``"current"``/``"replayed"``).
        Returns ``""`` when nothing is recorded, so unenriched units render as
        before. Mirrors :func:`escalation._annotated_side_header` but inline. The
        classification tag is colored semantically (DELETED red, ADDED green,
        MODIFIED yellow, unchanged dim) when color is enabled.
        """
        if not key:
            return ""
        from capybase.color import DIM, GREEN, RED, YELLOW

        s = self.style
        parts: list[str] = []
        kind = (md or {}).get(key)
        # Semantic color per classification: red=removed, green=added, yellow=changed.
        tag_color = {
            "added": GREEN, "deleted": RED, "modified": YELLOW, "unchanged": DIM,
        }.get(kind)
        label = {
            "added": "ADDED", "deleted": "DELETED",
            "modified": "MODIFIED", "unchanged": "unchanged",
        }.get(kind)
        if label and tag_color is not None:
            parts.append(s(f" — {label}", tag_color))
        elif label:
            parts.append(f" — {label}")
        subject = ((prov or {}).get(key) or {}).get("subject")
        if subject:
            parts.append(s(f" (introduced by `{subject}`)", DIM))
        return "".join(parts)

    def _interactive_menu(self, unit: ConflictUnit) -> str:
        """Present the menu and return the chosen action string."""
        self.out(
            f"\n  How do you want to resolve {unit.unit_id}?\n"
            "    1) paste a resolution\n"
            "    2) edit the file directly (then I validate + continue)\n"
            "    3) skip this unit (leave unmerged)\n"
            "    4) abort the rebase\n"
        )
        # RR29-66: unrecognized input RE-PROMPTS — the old
        # .get(choice, "skip") mapped a bare Enter to skip, and the
        # skip contract's stage-side hole then committed literal
        # markers on a fat-finger. Bounded at 5 attempts: a closed
        # stdin (Ctrl-D — the reader returns "") must not hang the
        # session; the bounded fall-through is the SAFE default
        # (skip: the unit stays unmerged, the stage refusal holds
        # the path open), journaled so the census sees it.
        for _attempt in range(5):
            choice = self.stdin_reader("  choice [1-4]: ").strip()
            _mapped = {"1": "paste", "2": "edit",
                       "3": "skip", "4": "abort"}.get(choice)
            if _mapped is not None:
                return _mapped
            self.out("  unrecognized choice — enter 1, 2, 3, or 4")
        try:
            self.journal.emit(
                "interactive_menu_unanswered",
                {"unit": unit.unit_id, "attempts": 5},
                step_index=self.step, unit_id=unit.unit_id)
        except Exception:  # noqa: BLE001 — telemetry only
            pass
        return "skip"

    def _interactive_paste(self, unit: ConflictUnit) -> UnitOutcome:
        """Read a pasted resolution and validate it through the full chain."""
        self.out("  paste the resolved text (Ctrl-D to finish):")
        pasted = self.stdin_reader("", multiline=True)
        outcome = self._apply_manual_resolution(unit, pasted)
        self.journal.emit(
            "interactive_resolved",
            {"unit": unit.unit_id, "mode": "paste",
             "accepted": outcome.accepted is not None},
            step_index=self.step,
        )
        return outcome

    def _interactive_edit_file(
        self, path: str, *, restore_conflict: str | None = None
    ) -> bool:
        """Tell the human to edit the file in their editor; on their signal,
        read it back, and LOOP until no conflict markers remain (returning True)
        or the human gives up (returning False).

        ``restore_conflict``: when set (a whole-file escalation), the worktree
        currently holds the MODEL'S BROKEN SPLICE (marker-free) — Phase 1 wrote
        it before Phase 2 validated. Offering edit mode on that is wrong: the
        human would edit an already-resolved-but-broken file with no markers to
        resolve, and the prompt ("resolve the conflict markers") wouldn't match.
        So we FIRST write back the raw conflict buffer (with markers), so the
        human resolves the REAL conflict from scratch.

        On each Enter, if markers remain we tell the human and re-prompt (NOT
        return — a prior version printed "Re-offering" then returned False, which
        the caller treated as a skip, aborting the rebase on a single Enter
        before the human had resolved anything). The loop is bounded so a runaway
        can't spin forever; after the cap, return False (the caller skips the
        unit rather than silently aborting the whole rebase).
        """
        if restore_conflict is not None:
            self._write_worktree_only(path, restore_conflict)
            self.out(
                f"  (restored the raw conflict markers to {path} — the previous "
                "resolution attempt was broken; resolve the conflict fresh.)"
            )
        # s27-84: give the ABSOLUTE path — in candidate/dry-run mode the
        # orchestrator's repo is a throwaway worktree, and the repo-relative
        # path sent the human to edit their OWN checkout (the worktree copy
        # never changed; 50 re-prompts; unit skipped).
        _abs = (Path(self.git.repo) / path)
        self.out(
            f"  edit {_abs} in your editor now (resolve the conflict markers,\n"
            "  save, and return here). Press Enter when done."
        )
        max_reprompts = 50  # generous; a human genuinely working won't hit this
        for _ in range(max_reprompts):
            self.stdin_reader("")
            text = self.git.read_worktree_file(path).decode("utf-8", errors="replace")
            # Use line-anchored marker detection (contains_markers), NOT loose
            # substring matching: a file with ``// =====`` comment banners would
            # false-positive on ``"=======" in text`` and loop forever claiming
            # "markers still present" when none are. Real git conflict markers
            # start at column 0.
            from capybase.adapters.parsers import contains_markers

            if not contains_markers(text):
                self.journal.emit(
                    "interactive_resolved",
                    {"path": path, "mode": "edit", "accepted": True},
                    step_index=self.step,
                )
                return True
            # Markers still present: re-prompt (the message says "re-offer" — now
            # it actually does). The human presses Enter again after editing more.
            self.out(
                self._warn(
                    "! conflict markers still present in "
                    + path
                    + " — not done editing."
                )
            )
            self.out("  Edit the file, remove all markers, save, and Press Enter again.")
            self.journal.emit(
                "interactive_resolved",
                {"path": path, "mode": "edit", "accepted": False,
                 "reason": "markers remained (re-prompting)"},
                step_index=self.step,
            )
        # Cap hit: the human couldn't clear the markers. Return False so the
        # caller skips this unit (the rebase stays stopped), rather than aborting.
        self.out(
            f"  giving up on {path} after repeated attempts — markers still "
            f"present. This unit will be skipped."
        )
        return False

    def _stage_after_edit(self, path: str, result: StepResult) -> None:
        """After a direct edit, stage the file. RR29-78 (the honest
        posture, the blueprint's docstring option): the human owns the
        content and this seat stages WITHOUT a verify_file pass — a
        gate here would block the human's mid-workflow intent on
        shapes the downstream rebase gate and test gate judge anyway
        (the pick fails loudly downstream if the edit broke the
        build). The paste path IS validated (_apply_manual_resolution
        -> verify); the edit path deliberately is not."""
        self.git.stage_paths([path])
        self.journal.emit(
            "file_staged", {"path": path, "via": "interactive_edit"},
            step_index=self.step, path=path,
        )

    def _apply_manual_resolution(
        self, unit: ConflictUnit, pasted: str
    ) -> UnitOutcome:
        cand = CandidateResolution(
            candidate_id=f"{unit.unit_id}:manual",
            unit_id=unit.unit_id,
            model_name="human",
            prompt_version="manual.v1",
            resolved_text=pasted,
            explanation="provided by human via manual mode",
            provenance="manual",
        )
        validation = self.verification.verify(unit, cand)
        self.journal.emit(
            "candidate_validated",
            {
                "candidate_id": cand.candidate_id,
                "passed": validation.passed,
                "hard_failures": [f.message for f in validation.hard_failures],
            },
            step_index=self.step,
            path=unit.path,
            unit_id=unit.unit_id,
        )
        if self.config.journal.enabled and self.config.journal.store_validations:
            self.journal.store_validation(validation)
        outcome = UnitOutcome(unit=unit, validation=validation, attempts=[cand])
        if not validation.passed:
            for hf in validation.hard_failures:
                self.out(f"  ! rejected: [{hf.validator}] {hf.message}")
            return outcome
        outcome.accepted = cand
        self.journal.emit(
            "candidate_accepted",
            # S29-375b: the via field rides manual's accept too
            # (every other accept payload names its mechanism;
            # the label fold keys final contributors on it)
            {"candidate_id": cand.candidate_id, "via": "manual"},
            step_index=self.step,
            path=unit.path,
            unit_id=unit.unit_id,
        )
        # S29-375: the direct-emitter seam completion (the
        # counterfactual coverage note's remaining cascade
        # gaps — each probed live: accepted, zero
        # counterfactual events under the switch). The same
        # one-line shadow call the acceptance recorder makes.
        try:
            self._counterfactual_shadow(
                unit, "manual", cand.resolved_text)
        except Exception:  # noqa: BLE001 — shadow, best-effort
            pass
        return outcome



def _default_stdin_reader(prompt: str, *, multiline: bool = False) -> str:
    """Read input from the terminal.

    Single-line mode (the default): the prompt is printed (no trailing newline)
    and ONE line is read — this is what the menu choice and "press Enter when
    done" prompts need, so typing ``4`` + Enter returns immediately.

    Multi-line mode (``multiline=True``): used for pasted resolutions. Reads
    lines until EOF (Ctrl-D) and joins them — a pasted block has no natural
    terminator, so the human signals the end explicitly.

    The split is load-bearing: the old implementation always read until EOF,
    which meant a menu choice like ``4`` was swallowed and never returned — the
    program blocked until Ctrl-C, ignoring the choice. Single-line callers must
    pass the default; only paste callers opt into multiline.
    """
    # print(end=...) so the prompt sits on the same line as the typed input
    # (print(prompt) would push the user's response onto the next line).
    print(prompt, end="", flush=True)
    if not multiline:
        try:
            return input()
        except EOFError:
            return ""
    chunks: list[str] = []
    try:
        while True:
            line = input()
            chunks.append(line)
    except EOFError:
        pass
    return "\n".join(chunks)


def _is_interactive_terminal() -> bool:
    """True iff stdin is a real terminal (a human is present).

    The interactive fallback fires only when this is True, so it never blocks a
    non-TTY run (CI, piped input). Tests force it on/off by monkeypatching this
    function (they can't provide a real TTY)."""
    import sys
    return bool(getattr(sys.stdin, "isatty", lambda: False)())


def _toml_dump_config(config: Config) -> str:
    """Minimal TOML serializer for the config snapshot (stdlib only).

    One loop over the configuration's dictionary-valued fields: a hand
    list ages against the schema, and the one here had already dropped
    the mechanism-bearing sections (structural, memory, systemone,
    calibration, routing, budget, counterfactual) from the session's
    record."""
    lines: list[str] = []

    def emit_section(name: str, d: dict) -> None:
        lines.append(f"[{name}]")
        for k, v in d.items():
            lines.append(f"{k} = {_toml_value(v)}")
        lines.append("")

    for name, section in config.model_dump().items():
        if isinstance(section, dict):
            emit_section(name, section)
    return "\n".join(lines)


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return '"' + str(v).replace('"', '\\"') + '"'
