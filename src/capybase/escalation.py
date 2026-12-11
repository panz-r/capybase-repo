"""Escalation: when capybase stops, write a useful review bundle.

The bundle explains why the agent stopped, the file/unit involved, the best
candidate it had, the validation failures, any test output, and the exact
command to resume. This makes the MVP useful even when it cannot auto-resolve.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

from capybase.conflict_model import (
    CandidateResolution, ConflictSide, ConflictUnit, VerificationResult,
    SIDE_LABEL_BASE, SIDE_LABEL_CURRENT_UPSTREAM, SIDE_LABEL_REPLAYED)
from capybase.session import SessionPaths


def write_review_bundle(
    paths: SessionPaths,
    *,
    reason: str,
    step_index: int | None = None,
    unit: ConflictUnit | None = None,
    candidate: CandidateResolution | None = None,
    alternates: list[CandidateResolution] | None = None,
    validation: VerificationResult | None = None,
    test_output: str | None = None,
    resume_hint: str | None = None,
    consensus: dict | None = None,
    resurrections: list | None = None,
    advisories: list[str] | None = None,
    reconciliation_report: str | None = None,
) -> Path | None:
    """Advisory wrapper: never raises (s27-74, ninth pass). Every call site
    treats the bundle as best-effort — a disk-full/serialization failure
    must not turn a clean escalation into a traceback with a stale run
    lock. The real work lives in _write_review_bundle_impl."""
    try:
        return _write_review_bundle_impl(
            paths, reason=reason, step_index=step_index, unit=unit,
            candidate=candidate, alternates=alternates,
            validation=validation, test_output=test_output,
            resume_hint=resume_hint, consensus=consensus,
            resurrections=resurrections, advisories=advisories,
            reconciliation_report=reconciliation_report)
    except Exception:  # noqa: BLE001 — advisory by contract
        import logging
        logging.getLogger(__name__).debug(
            "review bundle not written", exc_info=True)
        # RR29-83: None on failure — the old fallback returned the
        # SAME path the callers print, so a missing artifact was
        # indistinguishable from a complete one (four sites said
        # "review bundle: final/review-bundle.md" unconditionally).
        return None


def _write_review_bundle_impl(
    paths: SessionPaths,
    *,
    reason: str,
    step_index: int | None = None,
    unit: ConflictUnit | None = None,
    candidate: CandidateResolution | None = None,
    alternates: list[CandidateResolution] | None = None,
    validation: VerificationResult | None = None,
    test_output: str | None = None,
    resume_hint: str | None = None,
    consensus: dict | None = None,
    resurrections: list | None = None,
    advisories: list[str] | None = None,
    reconciliation_report: str | None = None,
) -> Path:
    """Write ``final/review-bundle.md`` and return its path.

    ``alternates`` are other cluster representatives from the consensus vote;
    when present they're rendered as a side-by-side comparison so the developer
    can pick between the top-K variations. ``consensus`` carries the entropy/
    agreement stats for display.

    ``resurrections`` is a list of :class:`resurrection.ResurrectionFinding`
    (deliberately-deleted content the merge result brought back). When present a
    ``## suspected resurrections`` section lists each finding so the developer
    can decide whether the reanimation was intentional or an undo of a cleanup.

    ``advisories`` is a list of human-readable strings from advisory journal
    events (#idea 4): subsystems that degraded silently during the run (e.g.
    "history unavailable: rebase plan build failed"). When present, a
    ``## advisories`` section lists them so the human sees WHY a history feature
    may not have applied, not just that the conflict escalated.

    ``reconciliation_report`` is the pre-rendered §13 comment-reconciliation
    report (from :func:`comment_reconciler.render_reconciliation_report`).
    When present, it's appended verbatim so the reviewer sees what the comment
    pass did (or failed to do) — counts + notable decisions + last verifier
    feedback. Rendered on BOTH success and failure (was failure-only before).
    """
    paths.final.mkdir(parents=True, exist_ok=True)
    out = paths.final / "review-bundle.md"
    lines: list[str] = []
    lines.append("# capybase review bundle\n")
    lines.append(f"- **session:** `{paths.session_id}`")
    if step_index is not None:
        lines.append(f"- **step:** {step_index}")
    lines.append(f"- **stop reason:** {reason}")
    if resume_hint:
        lines.append(f"- **to resume:** `{resume_hint}`")
    lines.append("")

    if unit is not None:
        lines.append("## conflict unit")
        lines.append(f"- path: `{unit.path}`")
        lines.append(f"- unit id: `{unit.unit_id}`")
        lines.append(f"- type: {unit.conflict_type} / {unit.unit_kind}")
        if unit.language:
            lines.append(f"- language: {unit.language}")
        lines.append("")
        lines.append(f"### {SIDE_LABEL_BASE} (common ancestor)")
        _append_fenced(lines, unit.base.text)
        lines.append(_annotated_side_header(unit, SIDE_LABEL_CURRENT_UPSTREAM, "current"))
        _append_fenced(lines, unit.current.text)
        lines.append(_annotated_side_header(unit, SIDE_LABEL_REPLAYED, "replayed"))
        _append_fenced(lines, unit.replayed.text)
        lines.append("")
        # Side analysis: one line stating the conflict shape (e.g. "modify/delete:
        # CURRENT_UPSTREAM_SIDE DELETED this block"). Computed at extraction via
        # merge_intent.direction and stashed on structural_metadata. This is the
        # disambiguation that prevents a deliberate deletion from being read as an
        # addition. Omitted when no classification was recorded.
        md = _metadata_dict(unit, "merge_direction")
        summary = md.get("summary")
        if summary:
            lines.append(f"> **side analysis:** {summary}")
            lines.append("")

    if candidate is not None:
        lines.append("## best candidate")
        lines.append(f"- model: `{candidate.model_name}` (prompt `{candidate.prompt_version}`)")
        # Explicit provenance (#9 step 8), when the candidate carries it.
        provenance = getattr(candidate, "provenance", "") or ""
        if provenance:
            from capybase.provenance import provenance_label

            lines.append(f"- via: {provenance_label(provenance)}")
        lines.append(f"- self-reported confidence: {candidate.self_reported_confidence}")
        lines.append(f"- needs_human: {candidate.needs_human}")
        _append_fenced(lines, candidate.resolved_text)
        if candidate.explanation:
            # RR25-33: EVERY line rides the blockquote — the old
            # form prefixed only the first, and line 2+ escaped
            lines.append("")
            lines.extend(
                f"> {ln}".rstrip()
                for ln in str(candidate.explanation).splitlines())
        lines.append("")

    # Side-by-side top-K comparison: when consensus produced multiple clusters,
    # show the alternate variations so the developer can pick. This is the
    # "safe escalation" view — the model was uncertain, so we present the top
    # candidates for human judgment.
    if alternates:
        lines.append("## alternate candidates (consensus split)")
        if consensus:
            ent = consensus.get("entropy")
            agr = consensus.get("agreement_score")
            if ent is not None:
                lines.append("- consensus entropy: "
                             + _fmt_num(ent, ".2f"))
            if agr is not None:
                lines.append("- agreement score: "
                             + _fmt_num(agr, ".2f"))
            lines.append("")
        for i, alt in enumerate(alternates, 1):
            lines.append(f"### variation {i}")
            lines.append(f"- confidence: {alt.self_reported_confidence}")
            lines.append(f"- needs_human: {alt.needs_human}")
            if alt.explanation:
                # RR29-87: the RR25-33 escaping law — every line of a
                # multi-line explanation rides the blockquote (the
                # best-candidate site at ~148 already does); a raw
                # multi-line or '##'-leading explanation restructured
                # the bundle the human_review route advertises.
                lines.append("- explanation:")
                lines.extend(
                    f"> {ln}".rstrip()
                    for ln in str(alt.explanation).splitlines())
            _append_fenced(lines, alt.resolved_text)
            lines.append("")

    if validation is not None:
        lines.append("## verification")
        lines.append(f"- passed: {validation.passed}")
        for hf in validation.hard_failures:
            lines.append(f"- HARD [{hf.validator}]: {hf.message}")
        for w in validation.warnings:
            lines.append(f"- warn [{w.validator}]: {w.message}")
        lines.append("")

    if test_output:
        lines.append("## test output")
        _append_fenced(lines, test_output)
        lines.append("")

    if resurrections:
        lines.append("## suspected resurrections")
        lines.append(
            "The rebase result brought back content the target branch deliberately "
            "deleted (a cleanup predating the replayed commits). Review whether each "
            "reanimation was intentional or an accidental undo of the deletion."
        )
        lines.append("")
        for finding in resurrections:
            commit = getattr(finding, "deleting_commit", "") or "(unknown commit)"
            n = getattr(finding, "resurrected_line_count", 0) or 0
            lines.append(
                f"### `{finding.path}` — {n} lines back (removed by `{commit}`)"
            )
            for blk in finding.blocks[:3]:
                cov = getattr(blk, "coverage", 0.0)
                lines.append("- block ("
                             + _fmt_num(cov, ".0%")
                             + " coverage):")
                shown = blk.text.split("\n")
                if len(shown) > 20:
                    shown = shown[:20] + [
                        f"... ({len(shown) - 20} more lines)"]
                _append_fenced(lines, "\n".join(shown))
        lines.append("")

    if advisories:
        lines.append("## advisories")
        lines.append(
            "History-aware subsystems that degraded silently during this run. "
            "If a feature you expected (future probe, obligations, branch intent) "
            "didn't apply, the reason is likely here."
        )
        lines.append("")
        for a in advisories:
            lines.append(f"- {a}")
        lines.append("")

    if reconciliation_report:
        # The §13 comment-reconciliation report is pre-rendered by the caller
        # (comment_reconciler.render_reconciliation_report). Append verbatim.
        lines.append(reconciliation_report.rstrip("\n"))
        lines.append("")

    # RR29-83: temp-file + os.replace — a single non-atomic
    # write_text left a TRUNCATED bundle on ENOSPC mid-flush, and
    # the human_route's callers print the path unconditionally (a
    # half-written artifact indistinguishable from a complete one).
    # The law lives in atomic_io (its head note names the
    # adjudication each spelling must satisfy); this bytes form stays
    # inline because its FIXED .partial name is lawful only under the
    # writer-unique-by-construction leg — an adjudication a copier of
    # the pid-tagged spelling may not satisfy.
    import os as _os_atomic
    _tmp = out.with_name(out.name + ".partial")
    try:
        # RR60-04: the bundle embeds the conflict sides verbatim —
        # carriers for non-UTF-8 files; the strict write lost the
        # HUMAN-REVIEW deliverable for exactly the files a human
        # most needs to see (contained by the never-raises wrapper,
        # silently).
        _tmp.write_bytes("\n".join(lines).encode(
            "utf-8", "surrogateescape"))
        _os_atomic.replace(_tmp, out)
    finally:
        # the artifact law's cleanup leg: a failed write must not
        # litter the fixed .partial name for the next run to trip on
        if _tmp.exists():
            try:
                _tmp.unlink()
            except OSError:
                pass   # a rival's replace already took it; nothing ours
    return out


# ---------------------------------------------------------------------------
# Side classification + provenance rendering (modify/delete disambiguation)
#
# A conflict unit's three sides are raw text; without a label saying what each
# side *did*, a deliberate deletion (current side empty, base full) can look
# like an addition in the non-empty replayed side. These helpers annotate each
# side header with its classification (DELETED / ADDED / MODIFIED / unchanged)
# and the commit that introduced it (already-collected provenance), and render
# a one-line side-analysis stating the conflict shape. This is the single fix
# that would have made the edit_file.rs modify/delete conflict unambiguous.


# Human-readable label for a side's classification, appended to its header.
_SIDE_LABEL = {
    "added": "ADDED this content",
    "deleted": "DELETED this block",
    "modified": "MODIFIED this block",
    "unchanged": "unchanged from base",
}


def _append_fenced(lines: list, text) -> None:
    """RR25-33: the fence OUTGROWS any backtick run inside the
    content — a Markdown/Rust-doc/Python-docstring conflict with
    embedded ``` prematurely closed the hardcoded fence and broke
    the bundle's rendering."""
    t = text if isinstance(text, str) else ""
    max_ticks = max(
        (len(m.group(0)) for m in re.finditer(r"`+", t)),
        default=0)
    fence = "`" * max(3, max_ticks + 1)
    lines.append(fence)
    lines.append(t)
    lines.append(fence)


def _fmt_num(val, spec: str) -> str:
    """RR25-33: format numeric fields defensively — a string or
    non-finite value renders as itself, never a ValueError that
    silently aborts the whole bundle (the :.2f / :.0% crash
    class)."""
    if (isinstance(val, (int, float))
            and not isinstance(val, bool)
            and math.isfinite(val)):
        return format(val, spec)
    return str(val)


def _metadata_dict(unit: ConflictUnit, key: str) -> dict:
    """RR25-33: structural_metadata values are DATA — provenance
    or merge_direction as a plain string (a real wire shape)
    crashed .get and the exception swallowed the whole bundle."""
    # RR29-83: the metadata itself may be None (pydantic does NOT
    # normalize model_copy(update={"structural_metadata": None}) —
    # RR15-44's own warning); .get on None raised AttributeError and
    # the wrapper's swallow dropped the WHOLE bundle to a DEBUG log.
    v = (unit.structural_metadata or {}).get(key)
    return v if isinstance(v, dict) else {}


def _annotated_side_header(unit: ConflictUnit, display_label: str, side_key: str) -> str:
    """Render ``### <label> — <classification> (<N lines>; <provenance>)``.

    ``side_key`` is the key into ``structural_metadata["merge_direction"]`` and
    ``["provenance"]`` (``"current"`` or ``"replayed"``). Falls back to the bare
    header when no classification is recorded, so older units still render fine.
    """
    md = _metadata_dict(unit, "merge_direction")
    kind = md.get(side_key)
    annotation = _SIDE_LABEL.get(kind, "")
    parts = [display_label]
    if annotation:
        parts.append(f"— {annotation}")
    # RR17-30: the house line model is splitlines — an EMPTY side is
    # 0 lines (the old count("\n")+1 said 1), and a single
    # newline-terminated line is 1 (the old form said 2: it counted
    # the terminator as a line of content).
    text = getattr(_side(unit, side_key), "text", "") or ""
    n = len(text.splitlines())
    parts.append(f"({n} lines)")
    prov = _metadata_dict(unit, "provenance").get(side_key)
    prov = prov if isinstance(prov, dict) else {}
    subject = prov.get("subject")
    if subject:
        parts.append(f"introduced by `{subject}`")
    return f"### {' '.join(parts)}"


def _side(unit: ConflictUnit, side_key: str) -> ConflictSide:
    """The ConflictSide object for ``side_key`` ('current' | 'replayed' | 'base')."""
    return getattr(unit, side_key)
