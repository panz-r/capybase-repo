"""Conflict extraction: build ConflictUnits from a conflicted worktree file.

Given the stage 1/2/3 blobs (BASE / CURRENT_UPSTREAM_SIDE /
REPLAYED_COMMIT_SIDE) and the conflict-marked worktree text, produce one
``ConflictUnit`` per ``<<<<<<< ... >>>>>>>`` marker block. Each unit carries
its exact ``marker_span`` so the orchestrator can later splice an accepted
resolution into the file precisely.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from typing import TYPE_CHECKING

from capybase.adapters.parsers import MarkerBlock, parse_marker_blocks
from capybase.conflict_model import (
    ConflictSide, ConflictUnit, reembed_in_placement,
    SIDE_LABEL_BASE, SIDE_LABEL_CURRENT_UPSTREAM, SIDE_LABEL_REPLAYED)
from capybase.merge_intent import direction, modify_delete_summary
from capybase.union_text import newline_lines
from capybase.git_backend import (
    STAGE_BASE,
    STAGE_CURRENT,
    STAGE_REPLAYED,
    GitBackend,
    UnmergedPath,
)

if TYPE_CHECKING:
    from capybase.config import FutureConfig, StructuralConfig

# Language inference from file extension. The single source of truth is
# ``language.EXTENSION_TO_LANGUAGE``; aliased locally as ``_EXT_LANG`` so the
# detect_language reads naturally.
from capybase.adapters.language import EXTENSION_TO_LANGUAGE as _EXT_LANG
from capybase.langs import is_c_family


def detect_language(path: str) -> str | None:
    # RR39-58: splitext on the SANITIZED head — rfind(".") matched
    # directory dots ("v1.0/lib" -> ".0/lib") and trailing status
    # annotations ("src/util.rs (deleted)" -> ".rs (deleted)"), both
    # missing _EXT_LANG and silently skipping syntax validation, jury
    # review, and comment reconciliation. The head keeps the
    # ':line:col' strip (the -U0 path shape) and drops ' -> ' renames
    # and parenthesized annotations.
    import os as _os
    # ':line:col' strip. Documented trade (the review pass): a Windows
    # drive-letter path ("C:\\repo\\m.py") loses everything before the
    # colon and returns None — language detection degrades, validation
    # skips; the harness's paths are repo-relative (POSIX), and the
    # alternative (splitting only on the LAST colon) re-admits the
    # ":1:0" shape this strip exists to remove.
    head = path.split(":")[0]
    head = head.split(" -> ")[-1].split(" (")[0].strip()
    ext = _os.path.splitext(head)[1].lower()
    if not ext:
        return None
    return _EXT_LANG.get(ext)


def looks_like_text(data: bytes) -> bool:
    """Heuristic: reject NUL bytes (binary). Allow valid UTF-8; for
    non-UTF-8 bytes, allow latin-1 ONLY when the decoded text is
    predominantly printable — latin-1 maps every byte 0x00-0xFF, so a
    bare decode can never raise and accepted ANY NUL-free binary
    (RR15-26: random bytes classified as text and leaked into prompts)."""
    if b"\x00" in data:
        return False
    try:
        data.decode("utf-8")
        return True
    except UnicodeDecodeError:
        text = data.decode("latin-1")
        if not text:
            return True
        # RR39-59: \f and \v are standard ASCII whitespace (GNU/C++
        # page-break headers) — penalizing them classified legacy
        # source trees as binary.
        printable = sum(1 for ch in text
                        if ch.isprintable() or ch in "\r\n\t\f\v")
        return printable / len(text) > 0.85


def looks_like_text_via_stages(git: GitBackend, path: str) -> bool:
    """Worktree-first text classification with an index-stage fallback.

    An AU/UA modify/delete conflict can leave the worktree without the
    file — the classification then falls back to the index's STAGE BLOBS
    (the conflict is real; "non-text file" was a false skip label for
    it). One law for every classifier: the extractor site (RR15-25) and
    the policy gate (RR20-68 — it runs FIRST in the orchestrator
    pipeline, so a false skip there shadows the extractor's fallback).
    """
    try:
        return looks_like_text(git.read_worktree_file(path))
    except Exception:  # noqa: BLE001 - worktree file may be absent
        for stage in (STAGE_CURRENT, STAGE_REPLAYED, STAGE_BASE):
            try:
                blob = git.read_stage_blob(path, stage)
                if blob:
                    return looks_like_text(blob)
            except Exception:  # noqa: BLE001 - stage may not exist
                continue
        return False


class ConflictExtractor:
    def __init__(
        self,
        git: GitBackend,
        *,
        structural_config: "StructuralConfig | None" = None,
        structural_context: bool = False,
        future_config: "FutureConfig | None" = None,
    ) -> None:
        self.git = git
        self.structural_config = structural_config
        # AST context-enrichment activation ([features] structural_context;
        # was StructuralConfig.enabled before schema v2).
        self.structural_context = structural_context
        self.future_config = future_config

    def extract_file_units(
        self,
        path: str,
        step_index: int,
        session_id: str,
        *,
        unmerged: UnmergedPath | None = None,
    ) -> list[ConflictUnit]:
        """Extract all ConflictUnits from one conflicted file.

        Reads stages 1/2/3 and the worktree text. If the file has no marker
        blocks but is unmerged (e.g. add/add handled by content merge), an
        empty list is returned and the caller escalates.

        Modify/delete (mode ``AU``/``UA``) is the whole-file variant: one side
        deleted the path, the other modified it. There are no ``<<<<<<<``
        markers, and the deleting side has *no* stage blob (so the unconditional
        three-stage read below would raise). We detect it first and emit a
        single ``whole_file`` unit whose deleting side is empty text; the
        downstream pipeline (structural → block-capture) decides keep vs.
        delete. ``marker_span`` is ``None`` — the resolved text IS the file.
        """
        mode = unmerged.mode if unmerged is not None else "UU"
        if mode in ("AU", "UA"):
            return self._extract_whole_file_units(
                path, step_index, session_id, mode, unmerged
            )

        # Add/add (AA): no stage-1 base exists. Git's own content merge for
        # add/add used an empty base; do the same so the marker blocks
        # extract (libuv-0019's test-emfile.c: both sides re-added the file,
        # the stage-1 read raised, and the step escalated as "all conflicted
        # paths are unsupported" — a crash misread as a policy boundary).
        try:
            base_bytes = self.git.read_stage_blob(path, STAGE_BASE)
        except Exception:  # noqa: BLE001 — missing stage = empty base
            base_bytes = b""
        # s27-67 review: same tolerance for synthesized shapes missing a
        # content stage ({2}-only has no stage 3; {3}-only has no stage 2).
        try:
            current_bytes = self.git.read_stage_blob(path, STAGE_CURRENT)
        except Exception:  # noqa: BLE001 — missing stage = empty
            current_bytes = b""
        try:
            replayed_bytes = self.git.read_stage_blob(path, STAGE_REPLAYED)
        except Exception:  # noqa: BLE001 — missing stage = empty
            replayed_bytes = b""
        worktree_bytes = self.git.read_worktree_file(path)

        # RR58-08: surrogateescape at the pipeline's FRONT DOOR —
        # errors="replace" minted U+FFFD into every unit's sides
        # before any merge (RF-965's strongest straggler: the whole
        # downstream byte-fidelity campaign ran on already-corrupted
        # text). Carriers ride exactly (RR57-03's cells idiom).
        base_text = base_bytes.decode("utf-8", "surrogateescape")
        current_text = current_bytes.decode("utf-8", "surrogateescape")
        replayed_text = replayed_bytes.decode("utf-8", "surrogateescape")
        worktree_text = worktree_bytes.decode("utf-8", "surrogateescape")

        blocks = parse_marker_blocks(worktree_text)
        units: list[ConflictUnit] = []
        base_oid = current_oid = replayed_oid = None
        if unmerged is not None:
            base_oid = unmerged.stages.get(STAGE_BASE)
            current_oid = unmerged.stages.get(STAGE_CURRENT)
            replayed_oid = unmerged.stages.get(STAGE_REPLAYED)

        base_side = ConflictSide(
            label=SIDE_LABEL_BASE, text=base_text, blob_oid=base_oid
        )

        for idx, block in enumerate(blocks):
            unit_id = _unit_id(path, step_index, idx)
            units.append(
                ConflictUnit(
                    session_id=session_id,
                    step_index=step_index,
                    path=path,
                    language=detect_language(path),
                    conflict_type=unmerged.mode if unmerged else "UU",
                    unit_id=unit_id,
                    unit_kind="text_marker_block",
                    # RF-760: the block's OWN base interior rides the
                    # unit (the whole-file base_side stays for context)
                    marker_base_text=block.base_text,
                    base=base_side,
                    current=ConflictSide(
                        label=SIDE_LABEL_CURRENT_UPSTREAM,
                        text=block.current_text,
                        blob_oid=current_oid,
                    ),
                    replayed=ConflictSide(
                        label=SIDE_LABEL_REPLAYED,
                        text=block.replayed_text,
                        blob_oid=replayed_oid,
                    ),
                    original_worktree_text=worktree_text,
                    marker_span=block.span,
                    enclosing_symbol=_enclosing_symbol(worktree_text, block),
                    risk_tags=[],
                )
            )
        # Entity-boundary splitting: expand each oversized marker-block unit
        # that spans multiple top-level C/C++ entities into one sub-unit per
        # entity. The sub-spans partition the parent marker_span exactly, so the
        # existing multi-hunk splice reassembles them unchanged. Runs BEFORE the
        # enrichment passes (provenance, sibling metadata, structural, diff3,
        # severity, features, merge-direction) so every sub-unit is enriched as a
        # first-class unit. A no-op (returns [unit]) when disabled, the language
        # has no abstract parser, or the block doesn't span >1 entity.
        _language = detect_language(path)
        units = self._split_units(
            units,
            base_text=base_text,
            current_text=current_text,
            replayed_text=replayed_text,
            language=_language,
        )
        # Per-side provenance: attribute each side's blob to the
        # commit that introduced it. Advisory — never blocks resolution. The blob
        # OIDs come from the unmerged index (set above); this just enriches them.
        for u in units:
            try:
                u.structural_metadata["provenance"] = {
                    "base": _blob_provenance(self.git, u.base.blob_oid),
                    "current": _blob_provenance(self.git, u.current.blob_oid),
                    "replayed": _blob_provenance(self.git, u.replayed.blob_oid),
                }
            except Exception:  # noqa: BLE001 - provenance is advisory
                pass
        # Record sibling units in each unit's structural_metadata so downstream
        # (context builder, future RAG/structural views) knows there are other
        # resolvable conflict blocks in the same file. This is the seam that
        # lets the context window avoid bleeding across a sibling marker block
        # — without it the model may see another block's raw ``<<<<<<<`` lines
        # as ordinary context and be confused.
        if len(units) > 1:
            siblings = [
                {"unit_id": u.unit_id, "marker_span": list(u.marker_span)}
                if u.marker_span is not None
                else {"unit_id": u.unit_id, "marker_span": None}
                for u in units
            ]
            for u in units:
                u.structural_metadata["sibling_units"] = siblings
                u.structural_metadata["sibling_count"] = len(units)
        # Full-file context: stamp the whole-file three-way shape (line counts,
        # churn vs base, asymmetry/deletion direction) on every unit. Region
        # fragments cannot answer "which side rewrote the file" — the reverted
        # parent_deletion_override rule failed on exactly that confusion.
        # Numbers only (texts stay in the stage blobs, reachable via the
        # units' blob_oid), so stamping is cheap. Inherited by sub-splits via
        # _build_sub_unit's metadata merge. Computed AFTER _split_units so
        # sub-units receive it too.
        try:
            from capybase.merge_intent import full_file_context

            _ffc = full_file_context(base_text, current_text, replayed_text)
            for u in units:
                u.structural_metadata["full_file_context"] = dict(_ffc)
        except Exception:  # noqa: BLE001 - context stamping is advisory
            pass
        # Enrich units with abstract-parser structural data when configured and the
        # grammar is available. For each unit we resolve the lowest enclosing
        # AST node (the specific def/impl/struct) and record its text, type,
        # signature, and a base fingerprint of the original file. This lets the
        # context builder show a logical block instead of a blind line window,
        # and the AST-preservation validator prove unchanged nodes stay
        # structurally identical after splicing. Silently skipped when the lib
        # is absent or the language has no grammar — units keep unit_kind
        # "text_marker_block" and downstream code falls back to line windows.
        if self.structural_context and self.structural_config:
            _enrich_structural(units, worktree_text, base_text, self.structural_config)
        # Diff3 marker refinement: recompute the tightest
        # conflict boundaries via `git merge-file`. This is logically SEPARATE
        # from the structural enrichment above — it only rewrites the side/base
        # texts recorded for resolution (advisory; splicing still uses worktree
        # coordinates). It must run even when [structural] is disabled, because
        # the accurate refined base is what scopes the SBCR combination search
        # (a non-empty refined base = modification conflict; empty = addition).
        # Gated by its own flag (default on) so it can be disabled for diagnostics.
        self._refine_diff3(
            units, base_side.text, current_text, replayed_text, _language)
        # Grade each unit's severity from pre-LLM signals. Done
        # AFTER structural enrichment so the definition-touching signal is known.
        # Pure function; never fails (defaults to "medium" on any error).
        for u in units:
            try:
                u.severity = compute_severity(u)
            except Exception:  # noqa: BLE001 - severity is advisory
                u.severity = "medium"
        # Conflict feature spine: flatten the conflict's
        # characteristics (size, balance, imbalance, touches-def, overlap,
        # sibling count, severity) into one stable dict on each unit. This is
        # the unified input vector the calibration flywheel and any learned
        # router consume; previously these signals were computed piecemeal and
        # discarded. Advisory — never blocks resolution.
        # RR39-34: merge_direction stamps BEFORE the feature spine —
        # _merge_kind_of reads the stashed cache, and the old order
        # (features first) computed the spine over an always-cold
        # cache: _merge_kind_of fell back to direction(whole_base, ...)
        # whose base is the whole merge-base file, so
        # conflict_features.merge_kind and metadata.merge_direction
        # permanently disagreed per unit (the routing vector and the
        # resolver classification consuming contradictory intents).
        self._enrich_merge_direction(units)
        for u in units:
            try:
                u.structural_metadata["conflict_features"] = conflict_features(u)
            except Exception:  # noqa: BLE001 - features are advisory
                pass
        return units

    def _enrich_merge_direction(self, units: list[ConflictUnit]) -> None:
        """Stash the ``direction()`` classification on each unit's metadata.

        Shared by the marker-block and whole-file extraction paths so the
        structural resolver's ``delete_side`` rule and block-capture see a
        consistent ``kind``/``deleting_side`` regardless of unit shape.
        Advisory — never blocks extraction.
        """
        for u in units:
            try:
                # RR32-08: classify at the grain the consumer rules
                # use. Marker units bind the WHOLE-FILE base with
                # block-region sides, so direction(whole_base, block,
                # block) counts every base line the block lacks as
                # deleted and stashes junk — a verbatim-base block
                # read modify_delete/current-deleted while the
                # resolver's delete_side rule, preferring the diff3
                # hunk, saw no deletion (block-capture's gate engaged
                # on the contradiction; the bundle annotated the
                # wrong side as DELETED). Prefer the refined triple
                # when present — the same refinement the resolver
                # prefers; whole-file units are already at the right
                # grain. A marker unit with no refinement keeps the
                # whole-file base, and _merge_direction_of withholds
                # the one label that grain cannot give.
                u.structural_metadata["merge_direction"] = (
                    _merge_direction_of(u))
            except Exception:  # noqa: BLE001 - classification is advisory
                pass

    # ------------------------------------------------------------------
    # Entity-boundary splitting
    # ------------------------------------------------------------------

    # Languages whose abstract parser yields reliable top-level entity spans
    # for splitting. The design targeted C/C++ (Family A); PYTHON and RUST
    # joined by MEASUREMENT + the parser-quality fix (the LANGS-extension
    # arc): python's 68 oversized corpus regions split 28 with sane
    # def/class/import points and the lowest comment-line rate of any
    # language (11% of firing regions). RUST was first DECLINED (its
    # oversize sides' points included INDENTED mid-body comments minted as
    # entity starts), then the registered revisit condition — "a
    # parser-quality fix, never a gate change alone" — was MET with two
    # laws: (1) the TRUE-TOP-LEVEL delimiter law (a fragment that closes
    # constructs opened before it dips below zero; points qualify only
    # where every delimiter kind sits at the recovered true top), and
    # (2) the rust ``let`` FileIR law (a rust ``let`` is only ever a local
    # variable — ``let``-headed field units are dropped; the mid-construct
    # fragments that defeated side-relative scoping no longer mint them).
    # Post-fix census: rust's indented-point disease collapsed (23 -> 6 of
    # 79 points; the comment-line remainder is the S27-extend guard's
    # DESIGNED doc-comment attachment, at cpp's own 24% level), 21 regions
    # would split, and the original diseased samples verify clean (the
    # polars in-body lets gone; sea-orm's survivor is a REAL impl-method
    # boundary with its doc attached).
    _SPLITTABLE_LANGS = frozenset({"c", "cpp", "c++", "python", "rust"})
    # what the diff3 refinement writes on a unit
    _REFINEMENT_KEYS = ("diff3_refined", "refined_placement", "diff3_projected")

    def _split_units(
        self,
        units: list[ConflictUnit],
        *,
        base_text: str = "",
        current_text: str = "",
        replayed_text: str = "",
        language: str | None = None,
    ) -> list[ConflictUnit]:
        """Expand oversized multi-entity units into per-entity sub-units.

        Always-on but adaptive: for each marker-block unit it attempts to split
        at top-level entity boundaries; units that can't or shouldn't split are
        returned unchanged. The decision to fire lives in ``_split_unit_at_entities``
        (splittable language, region above ``entity_split_min_lines``, >1 entity),
        not behind a master flag. Whole-file units (``marker_span is None``) are
        never split — there is no marker span to partition.

        The split reads each block's own base (``_own_base_text``): the count
        gate that fragments a base in parallel, and the parent-deletion
        census. A merge-style marker records none, and the diff3 refinement
        that derives one has its seat after this loop. So the marker units
        are refined once more, over the file's three texts, before the first
        unit is offered to the splitter. Those stamps are the split's alone
        and come off after it: a unit leaves carrying what the refinement's
        own seat writes.
        """
        fut = self.future_config
        out: list[ConflictUnit] = []
        offered = False
        for u in units:
            if u.marker_span is None or u.language not in self._SPLITTABLE_LANGS:
                out.append(u)
                continue
            if not offered:
                offered = True
                self._refine_diff3(
                    units, base_text, current_text, replayed_text, language)
            subs = _split_unit_at_entities(
                u,
                min_region_lines=fut.entity_split_min_lines if fut else 40,
                min_sub_lines=fut.entity_split_min_sub_lines if fut else 8,
            )
            # Statement-level splitting: RR-F-05 removed the block that
            # lived here (dead since birth — an 8-arg call into a 7-param
            # signature under a blanket except, with points that were
            # region-relative indices into the MARKER-LADEN worktree
            # text: no side-text mapping). FU-RR-F05 landed the redesign
            # INSIDE _split_unit_at_entities — a statement-level FALLBACK
            # point source in side-text coordinates
            # (_statement_split_points_side), lopsided-only, feeding the
            # existing lopsided machinery. The ladder itself still builds
            # nothing directly (the wiring pin's law stands).
            out.extend(subs)
        if offered:
            for u in units:
                for key in self._REFINEMENT_KEYS:
                    u.structural_metadata.pop(key, None)
        return out

    def _refine_diff3(
        self,
        units: list[ConflictUnit],
        base_text: str,
        current_text: str,
        replayed_text: str,
        language: str | None,
    ) -> None:
        """The diff3 refinement over ``units``; nothing while it is off."""
        if not (self.structural_config and self.structural_config.refine_with_diff3):
            return
        _refine_with_diff3(
            units,
            base_text,
            current_text,
            replayed_text,
            self.structural_config.diff_algorithm,
            project_separators=self.structural_config.project_separators,
            language=language,
        )

    def _extract_whole_file_units(
        self,
        path: str,
        step_index: int,
        session_id: str,
        mode: str,
        unmerged: UnmergedPath | None,
    ) -> list[ConflictUnit]:
        """Extract a single ``whole_file`` unit from a modify/delete conflict.

        ``mode`` is ``AU`` (stage 2 absent → upstream/current deleted; replayed
        modified) or ``UA`` (stage 3 absent → replayed deleted; upstream
        modified). The deleting side has no stage blob, so it is represented as
        empty ``text``; the keeper side is read from its stage. The worktree
        carries git's "version of <modified side> left in tree" — that is the
        keeper's full text and becomes ``original_worktree_text``.

        ``marker_span`` is ``None`` (the resolution IS the whole file); the
        resolved-text-as-whole-file path in the orchestrator/verifier handles
        the absent span. ``merge_direction`` is populated so block-capture's
        modify/delete gate fires.
        """
        stages = unmerged.stages if unmerged is not None else {}
        base_oid = stages.get(STAGE_BASE)
        current_oid = stages.get(STAGE_CURRENT)
        replayed_oid = stages.get(STAGE_REPLAYED)

        # base (stage 1) is present for classic AU/UA but may be absent for
        # synthesized stage shapes (a {2}-only entry is routed here as UA with
        # no base) — s27-67 review: degrade to an empty base instead of
        # raising, mirroring the add/add stage-1 tolerance.
        try:
            base_text = self.git.read_stage_blob(path, STAGE_BASE).decode(
                "utf-8", "surrogateescape"
            )
        except Exception:  # noqa: BLE001 — no base stage → empty
            base_text = ""
        if mode == "AU":
            # current (upstream) deleted → empty; replayed modified → keeper.
            current_text = ""
            replayed_text = (
                self.git.read_stage_blob(path, STAGE_REPLAYED)
                .decode("utf-8", "surrogateescape")
            )
        else:  # UA: replayed deleted → empty; current (upstream) modified → keeper.
            current_text = (
                self.git.read_stage_blob(path, STAGE_CURRENT)
                .decode("utf-8", "surrogateescape")
            )
            replayed_text = ""

        # RR15-25: an asymmetric modify/delete conflict can leave the
        # worktree WITHOUT the file (the deleting side unlinked it) —
        # the surviving side's stage text IS the worktree view.
        try:
            worktree_text = self.git.read_worktree_file(path).decode(
                "utf-8", "surrogateescape"
            )
        except OSError:
            worktree_text = current_text or replayed_text or ""

        unit = ConflictUnit(
            session_id=session_id,
            step_index=step_index,
            path=path,
            language=detect_language(path),
            conflict_type=mode,
            unit_id=_unit_id(path, step_index, 0),
            unit_kind="whole_file",
            base=ConflictSide(label=SIDE_LABEL_BASE, text=base_text, blob_oid=base_oid),
            current=ConflictSide(
                label=SIDE_LABEL_CURRENT_UPSTREAM, text=current_text, blob_oid=current_oid
            ),
            replayed=ConflictSide(
                label=SIDE_LABEL_REPLAYED, text=replayed_text, blob_oid=replayed_oid
            ),
            original_worktree_text=worktree_text,
            marker_span=None,
            enclosing_symbol=None,
            risk_tags=[],
        )
        units = [unit]
        # Provenance (the marker path does the same): the deleter's blob_oid is
        # None (no stage blob), so its provenance is empty; the keeper's carries
        # the commit that introduced it. Advisory — block-capture's "deleting
        # commit" context degrades gracefully when absent.
        try:
            unit.structural_metadata["provenance"] = {
                "base": _blob_provenance(self.git, base_oid),
                "current": _blob_provenance(self.git, current_oid),
                "replayed": _blob_provenance(self.git, replayed_oid),
            }
        except Exception:  # noqa: BLE001 - provenance is advisory
            pass
        self._enrich_merge_direction(units)
        return units


class SkippedPath:
    """A conflicted path capybase will not attempt (with a reason)."""

    def __init__(self, path: str, reason: str) -> None:
        self.path = path
        self.reason = reason

    def __repr__(self) -> str:  # pragma: no cover
        return f"SkippedPath(path={self.path!r}, reason={self.reason!r})"


def _unit_id(path: str, step_index: int, idx: int) -> str:
    return f"{path}:{step_index}:{idx}"


def _blob_provenance(git: object, blob_oid: str | None) -> dict:
    """Resolve a blob OID to its introducing commit (sha + subject). Returns an
    empty-record dict on absence/failure — provenance is advisory."""
    if not blob_oid:
        return {"sha": "", "subject": ""}
    sha, subject = git.last_touch_blob(blob_oid)  # type: ignore[attr-defined]
    return {"sha": sha, "subject": subject}


# ----------------------------------------------------------------------
# Entity-boundary sub-conflict splitting
# ----------------------------------------------------------------------
#
# Splits one oversized marker-block unit that spans multiple top-level C/C++
# entities into one sub-unit per entity. The sub-spans partition the parent
# ``marker_span`` exactly (non-overlapping, reverse-sortable for splice), so
# the existing multi-hunk splice reassembles them with no change.
#
# Entity boundaries come from the grammar-free abstract parser
# (``adapters.abstract_parser.parse_file``), which returns top-level entity
# spans for C at parse_confidence 1.0. A split point is an entity start line
# STRICTLY inside the marker block (not the block's own first line). We never
# split inside the marker scaffolding (the ``<<<<<<<`` / ``=======`` /
# ``>>>>>>>`` lines) — split points are content lines.

#: C++ access specifiers — a context boundary inside a class body.
_CC_ACCESS_SPEC_RE = re.compile(r"^\s*(public|protected|private)\s*:\s*$")
#: Control keywords that look like signatures but never start a member fn.
_CC_MEMBER_SKIP_WORDS = frozenset({
    "if", "for", "while", "switch", "catch", "do", "else", "return",
    "sizeof", "typeof", "static_assert", "using", "namespace", "template",
    "operator", "delete", "new",
})


def _class_member_split_points(side_text: str, language: str) -> list[int]:
    """Member-function boundaries inside a C++ class/struct body (depth-2).

    Sprint-19 P5, journal-only stage: the v3 entity splitter's top-level
    parser sees a class-with-methods as ONE entity, so an oversized region
    dominated by a single class yields one giant fragment and the unit
    escalates as oversized (protobuf-0055). This measures what a
    member-boundary split WOULD produce: the 0-based line offsets at
    which a member function definition starts (a signature-shaped line at
    the class's own body depth that opens a body), plus access-specifier
    resets. Depth is tracked RELATIVE to the enclosing class via an
    opener stack, so classes nested inside namespaces register. A later,
    calibrated stage may split on these points; they are already
    load-bearing beyond journaling — the member-split decline slices
    sides by them (see below).

    Best-effort heuristics on the CANONICAL MASKED lines (RR29-10/
    RF-688 — string interiors, char literals, and comments never
    classify or count); returns [] for non-C++ or unparseable input.
    The points are LOAD-BEARING: _try_member_split_decline slices
    sides by them.
    """
    if language not in ("cpp", "c++", "cc", "cxx", "hpp", "h"):
        return []
    if not side_text or not side_text.strip():
        return []
    lines = side_text.split("\n")
    # RR29-10 (RF-688): classification and brace tracking ride the
    # CANONICAL MASKED lines — the old raw walk's ignore-state only
    # skipped FUTURE lines (a line with two complete string literals
    # still armed in_string), every brace on the current raw line
    # counted (char literals '{' included), and /* { */ comments
    # leaked. These points are LOAD-BEARING since the member-split
    # decline slices sides by them — corrupted points fed the resolver
    # unbalanced fragments.
    from capybase.brace_utils import masked_lines
    masked = masked_lines(side_text, "cpp")
    points: list[int] = []
    # Opener stack: each entry is the brace depth INSIDE that opener's
    # body (depth after its '{'), plus whether it opened a class/struct.
    openers: list[tuple[int, bool]] = []

    def _in_class_body() -> bool:
        return bool(openers) and openers[-1][1]

    for i, raw in enumerate(lines):
        mline = masked[i] if i < len(masked) else raw
        stripped = raw.strip()
        m_stripped = mline.strip()
        if not m_stripped:
            continue
        if not stripped or m_stripped.startswith(("#",)):
            continue
        # Class-body classification BEFORE brace tracking so the opener's
        # own line is never a split point. While the INNERMOST opener is
        # the class, every line is directly in its body (a method body
        # would have pushed its own non-class opener on top).
        if _in_class_body():
            if _CC_ACCESS_SPEC_RE.match(m_stripped):
                points.append(i)
            else:
                first_word = ""
                if "(" in m_stripped:
                    head = m_stripped.split("(", 1)[0].split()
                    first_word = head[-1] if head else ""
                if (
                    "(" in m_stripped
                    and first_word not in _CC_MEMBER_SKIP_WORDS
                    and not m_stripped.endswith((";", ","))
                    and not m_stripped.startswith("}")
                ):
                    # Body must open within this line or the next two
                    # non-blank lines, with no ';' before that '{'.
                    window = m_stripped
                    j = i + 1
                    while ("{" not in window and ";" not in window
                           and j < len(lines) and j <= i + 2):
                        nxt = (masked[j] if j < len(masked)
                               else lines[j]).strip()
                        if nxt:
                            window += " " + nxt
                        j += 1
                    if "{" in window and ";" not in window.split("{", 1)[0]:
                        points.append(i)
        # Brace tracking (after classification) — on the masked line.
        is_class_opener = bool(
            re.search(r"\b(class|struct)\b", mline)) and (
            "{" in mline
            or _opens_soon(masked if len(masked) == len(lines)
                           else lines, i))
        for _ch in mline:
            if _ch == "{":
                openers.append((len(openers) + 1, is_class_opener))
            elif _ch == "}" and openers:
                openers.pop()
    # A multi-line signature flags at most its last line (continuation
    # lines end with ',' or carry no '('), so no adjacency dedup is
    # needed — specifiers may legitimately neighbor member starts.
    return sorted({p for p in points if p > 0})



def _opens_soon(lines: list[str], i: int, lookahead: int = 2) -> bool:
    """Whether a '{' appears within the next few non-blank lines (no ';')."""
    window = ""
    j = i + 1
    while j < len(lines) and j <= i + lookahead:
        nxt = lines[j].strip()
        if nxt:
            window += " " + nxt
        j += 1
    return "{" in window and ";" not in window.split("{", 1)[0]


def _side_entity_split_points(side_text: str, language: str) -> list[int]:
    """Content-line offsets (0-based) at which a top-level entity starts in ``side_text``.

    Parses ONE conflict side in isolation so the abstract parser sees real code
    rather than duplicated conflict sides. Returns entity-start line offsets
    strictly greater than 0 (the first entity at offset 0 is never a split point
    — it is the leading fragment's first line). Empty when parsing is unavailable
    or no interior entity boundary exists.
    """
    if not side_text or not side_text.strip():
        return []
    try:
        from capybase.adapters import abstract_parser
    except Exception:  # noqa: BLE001
        return []
    ir = abstract_parser.parse_file(side_text, language=language)
    if ir is None or ir.parse_confidence == 0.0:
        return []
    points = sorted({u.span[0] for u in ir.units if u.span[0] > 0})
    # Preprocessor safety (C/C++): never cut inside an #if/#ifdef/#ifndef
    # block. A cut there strands the #if in one sub-unit and its #endif in
    # another, so the splice reassembly produces an unbalanced preprocessor
    # tree (observed on sqlite-0040: a cross-sub-unit #endif imbalance the
    # Phase 2 repair couldn't attribute). A point inside a conditional is
    # lifted to the line where that conditional opens — the next fragment
    # starts there and carries the whole block.
    if is_c_family(language) and points:
        points = _hoist_points_out_of_conditionals(side_text, points)
    # Delimiter-depth safety: a true top-level entity boundary sits where the
    # running depth of ``{}``/``()``/``[]`` (strings, char literals, and
    # comments excluded) is the FRAGMENT'S TRUE TOP LEVEL. A candidate point
    # below it is mid-expression/mid-block — the abstract parser misread a
    # fragment (conflict sides start mid-construct, e.g. a switch statement's
    # case labels, so a low-indent statement inside the switch can look like
    # an entity start). Splitting there strands half an expression in each
    # sub-unit; the splice then has unbalanced delimiters the whole-file
    # repair can't attribute (observed on sqlite-0029: 4 unclosed braces at
    # a seam "outside all unit spans"). THE TRUE-TOP-LEVEL LAW (the rust
    # parser-quality fix): a side that begins inside a body CLOSES
    # constructs opened before it, so the unclamped running depth dips
    # negative and the componentwise minimum recovers the fragment's true
    # top — a point qualifies only where every delimiter kind sits AT that
    # minimum. The old zero-clamped scan couldn't see the dip, so an
    # in-body ``let`` in a mid-body fragment passed at side-relative depth
    # 0 (the parser minted it as a 'field' entity; whole-file parses were
    # always clean). Balanced fragments never dip: the minimum is 0 and
    # the check reduces to the old all-zero law exactly.
    _profile = _delimiter_depth_profile(side_text, language)
    _true_top = tuple(
        min(d[k] for d in _profile) if _profile else 0 for k in range(3))
    points = [
        p for p in points
        if (_profile[p - 1] if p > 0 else (0, 0, 0)) == _true_top
    ]
    # S27-extend (sea-orm-0011): never split between a doc comment /
    # attribute run and the item it annotates. A point at the ITEM line
    # sends the doc comment to the PREVIOUS fragment, whose spliced text
    # then ends with a dangling doc comment — 'expected item after doc
    # comment' on compile, the exact failure 0011's six error.rs units
    # all died on. Walk each point backward over the comment/attribute
    # run that precedes it so the run travels WITH its item.
    lines = side_text.split("\n")
    def _shift_before_annotations(pt: int) -> int:
        j = pt
        while j > 0:
            prev = lines[j - 1].strip()
            if (prev.startswith(("///", "//!", "//", "#[", "/*", "*", "#"))
                    and not prev.startswith(("#!", "#else", "#endif", "#if"))):
                j -= 1
            else:
                break
        return j
    # RR-N-20: filter AFTER the shift too — an entity preceded by a
    # line-0 comment/attribute run shifted to 0, violating the
    # strictly->0 contract and poisoning the count comparisons
    # asymmetrically (one side's first entity counted as a boundary,
    # the other's not → the symmetric paths declined into their
    # conservative fallbacks). A point shifting to 0 is simply dropped:
    # the entity belongs to the leading fragment. The old
    # `or points` fallback is deleted — it was dead code (non-empty
    # input always yields a non-empty shifted set), and a naive filter
    # in front of it would have resurrected the UNshifted point for the
    # single-entity shape, splitting the comment from its item (the
    # sea-orm-0011 dangling-comment class the shift exists to prevent).
    points = sorted(
        p for p in {_shift_before_annotations(p) for p in points if p > 0}
        if p > 0)
    return points


def _is_continuation_shaped(side_text: str, language: str) -> bool:
    """Whether ``side_text`` continues a construct opened ABOVE the conflict block.

    The broadcast fragment model assumes a no-structure side is a leading blob
    (a stale comment or deletion marker) whose entire content belongs to the
    first fragment. These shapes violate that assumption:

    - the first meaningful line is a ``case ...:`` / ``default:`` label — the
      side starts inside a switch whose ``switch (...) {`` opened before the
      conflict (the sqlite-0029 shape: both sides reorganize the case labels
      of one switch);
    - the first meaningful line OPENS by closing (``}`` / ``)`` / ``]``) — the
      side resumes inside a block opened above.

    Splitting such a region broadcasts continuation content into fragment 0
    ahead of the construct that owns it. Only meaningful for brace/switch
    languages; always False elsewhere (prose/config sides never hit this).
    """
    if language not in ("c", "cpp", "c++", "rust", "java", "javascript",
                        "typescript", "go", "swift", "kotlin", "scala", "dart"):
        return False
    for raw in side_text.split("\n"):
        line = raw.strip()
        if not line or line.startswith("//") or line.startswith("/*") or line.startswith("*"):
            continue
        if line.startswith(("case ", "case\t")) or line.startswith("default:") or line.startswith("default :"):
            return True
        if line[0] in "})]":
            return True
        return False
    return False


def _delimiter_depth_profile(
    side_text: str, language: str | None = None,
) -> "list[tuple[int, int, int]]":
    """Per-line-END UNCLAMPED running delimiter depths for ``{}``/``()``/``[]``.

    RF-688 (RR29-09): counted on the CANONICAL MASKED lines — the old
    hand-rolled char state machine had no ``#`` branch and persisted
    ``in_str``/``in_char`` across newlines: a C ``#include "x.h"``
    opened a phantom string that skipped every real brace until the
    next code quote (the depth profile flattens on the most common C
    prelude), and a Python ``# don't`` apostrophe set ``in_char`` and
    swallowed subsequent lines — the true-top split filter then
    admitted in-body points or rejected every real one. The canonical
    lexer handles every string form (raw, f-string, lifetimes, digit
    separators) AND both comment families per ``language``; the mask
    is length-preserving so line indices align with ``split("\n")``.

    Entry ``i`` is the ``(brace, paren, bracket)`` depth at the END of
    line ``i`` — UNCLAMPED, so a MID-CONSTRUCT fragment (a conflict
    side beginning inside a body) shows its enclosing-construct
    closures as NEGATIVE excursions.

    THE TRUE-TOP-LEVEL LAW (the rust parser-quality fix): a fragment
    that closes constructs opened before it dips below zero; the
    componentwise MINIMUM over the profile recovers the fragment's true
    top level (``-min``), and a candidate entity point is genuinely
    top-level only where every delimiter kind sits AT that minimum. The
    old zero-clamped scanner could not see the excursions at all, so an
    in-body ``let`` in a mid-body fragment sat at side-relative depth 0
    and passed as a boundary — the parser minted it as a 'field' entity
    (whole-file parses are clean; only fragments confused it).
    Balanced fragments never dip, so their minimum is 0 and the law
    reduces to the old all-zero check exactly.
    """
    from capybase.brace_utils import masked_lines
    depth = [0, 0, 0]  # {, (, [
    openers = {"{": 0, "(": 1, "[": 2}
    closers = {"}": 0, ")": 1, "]": 2}
    profile: list[tuple[int, int, int]] = []
    for mline in masked_lines(side_text, language):
        for ch in mline:
            if ch in openers:
                depth[openers[ch]] += 1
            elif ch in closers:
                depth[closers[ch]] -= 1
        profile.append((depth[0], depth[1], depth[2]))
    return profile


def _hoist_points_out_of_conditionals(
    side_text: str, points: list[int]
) -> list[int]:
    """Lift every ``points`` entry that sits inside a C preprocessor
    conditional to the line where its outermost enclosing conditional opens.

    A cut inside an ``#if`` / ``#ifdef`` / ``#ifndef`` block divides the
    opener from its ``#endif`` across two sub-units. The line where the
    conditional OPENS is a boundary that keeps the block whole: the next
    fragment starts there and carries the entire conditional. So a point
    at a non-zero conditional depth is not dropped but lifted to the
    opening line of the outermost conditional still open at that point —
    the one that took the depth from 0 to 1. Lifting to an inner opener
    instead would divide the OUTER conditional. A point already at depth
    0 stays where it is; a lifted point that lands on line 0 is no
    boundary at all (the first entity is never a split point).

    ``#else`` / ``#elif`` do not change depth. ``points`` are 0-based
    content-line offsets into ``side_text``; the result is sorted and
    deduplicated. Best-effort: a side whose ``#if`` / ``#endif`` lines do
    not balance leaves its tail inside an unclosed conditional, so later
    points lift to that unclosed opener — still a boundary that keeps
    what the side holds of the block together.
    """
    lines = side_text.split("\n")
    n = len(lines)
    # For every line, the opening line of the OUTERMOST conditional still
    # open there (None at conditional depth 0).
    outer_opener: list[int | None] = [None] * n
    openers: list[int] = []  # opening lines, outermost first
    for i, raw in enumerate(lines):
        stripped = raw.strip()
        if stripped.startswith("#"):
            body = stripped[1:].lstrip()
            directive = body.split(None, 1)[0] if body else ""
            if directive in ("if", "ifdef", "ifndef"):
                outer_opener[i] = openers[0] if openers else None
                openers.append(i)
                continue
            if directive == "endif":
                # the closer sits inside its block: it lifts like a point
                # between the opener and itself
                outer_opener[i] = openers[0] if openers else None
                if openers:
                    openers.pop()
                continue
        outer_opener[i] = openers[0] if openers else None
    return sorted({
        p if p >= n or outer_opener[p] is None else outer_opener[p]
        for p in points})




def _build_sub_unit(
    parent: ConflictUnit,
    sub_index: int,
    sub_span: tuple[int, int],
    cur_text: str,
    rep_text: str,
    base_text: str,
    n_subs: int,
    *,
    parent_meta: dict | None = None,
) -> ConflictUnit:
    """Construct one sub-``ConflictUnit`` from a partitioned span + sliced sides."""
    meta = {
        "parent_unit_id": parent.unit_id,
        "sub_unit_index": sub_index,
        "sub_unit_count": n_subs,
    }
    if parent_meta:
        meta.update(parent_meta)
    return ConflictUnit(
        session_id=parent.session_id,
        step_index=parent.step_index,
        path=parent.path,
        language=parent.language,
        conflict_type=parent.conflict_type,
        unit_id=f"{parent.unit_id}#s{sub_index}",
        unit_kind=parent.unit_kind,
        base=ConflictSide(
            label=parent.base.label, text=base_text, blob_oid=parent.base.blob_oid
        ),
        current=ConflictSide(
            label=parent.current.label, text=cur_text, blob_oid=parent.current.blob_oid
        ),
        replayed=ConflictSide(
            label=parent.replayed.label,
            text=rep_text,
            blob_oid=parent.replayed.blob_oid,
        ),
        original_worktree_text=parent.original_worktree_text,
        marker_span=sub_span,
        enclosing_symbol=parent.enclosing_symbol,
        risk_tags=list(parent.risk_tags),
        severity=parent.severity,
        structural_metadata=meta,
    )


def _stamp_class_member_candidate(
    unit: ConflictUnit,
    cur_text: str,
    rep_text: str,
    lang: str,
    reason: str,
) -> None:
    """Sprint-19 P5 (journal-only): record a would-split member-boundary measurement.

    Stamps ``structural_metadata["class_member_split_candidate"]`` when the
    entity-level split declined but a C++ class body carries >= 2 member-
    function boundaries — the protobuf-0055 class. Pure measurement: no
    behavior change; the orchestrator journals it at the oversized-skip
    sites so live runs quantify the addressable set before any enabling
    decision (the sprint-18 discipline: calibrate before gating).
    """
    if lang not in ("cpp", "c++", "cc", "cxx", "hpp", "h"):
        return
    try:
        cur_pts = _class_member_split_points(cur_text, lang)
        rep_pts = _class_member_split_points(rep_text, lang)
    except Exception:  # noqa: BLE001 — measurement must never break extraction
        return
    if max(len(cur_pts), len(rep_pts)) < 2:
        return
    unit.structural_metadata["class_member_split_candidate"] = {
        "decline_reason": reason,
        "current_member_points": len(cur_pts),
        "replayed_member_points": len(rep_pts),
        "current_offsets": cur_pts[:12],
        "replayed_offsets": rep_pts[:12],
        "region_lines": (unit.marker_span[1] - unit.marker_span[0] + 1)
        if unit.marker_span else 0,
    }


def _compute_parent_deletion_meta(unit: ConflictUnit) -> dict:
    """Compute parent-level deletion metadata for sub-units.

    Returns a dict with:
    - ``parent_has_deletions``: True if either side deleted >5 non-blank base
      lines relative to the other (a refactor vs small edit pattern).
    - ``parent_current_deleted_count``: number of base lines current deleted.
    - ``parent_replayed_deleted_count``: number of base lines replayed deleted.

    This lets downstream rules decline on sub-units whose parent had massive
    deletions — even when the fragment itself looks balanced. (Fixes the
    nlohmann-0020 Frankenstein merge: replayed deleted 102 lines, but each
    sub-unit fragment looked like a pure insertion.)

    The lines counted are the block's own base (``_own_base_text``): a marker
    unit's ``base`` is the whole file's, and read at that grain every line
    outside the block is one both sides dropped.
    """
    from difflib import SequenceMatcher

    base_lines = _own_base_text(unit).splitlines()
    cur_lines = (unit.current.text or "").splitlines()
    rep_lines = (unit.replayed.text or "").splitlines()

    # Count non-blank base lines deleted by each side (delete opcodes only).
    def _count_deleted(base_l: list[str], side_l: list[str]) -> int:
        sm = SequenceMatcher(None, base_l, side_l, autojunk=False)
        # RR29-16: NON-BLANK base lines only, per the contract ("True
        # if either side deleted >5 non-blank base lines") — raw opcode
        # lengths let a reformat that drops 6 blank lines set
        # parent_has_deletions=True and trip the massive-deletion
        # declines on a genuinely additive merge.
        return sum(
            sum(1 for bl in base_l[i1:i2] if bl.strip())
            for tag, i1, i2, _j1, _j2 in sm.get_opcodes()
            if tag == "delete"
        )

    cur_del = _count_deleted(base_lines, cur_lines)
    rep_del = _count_deleted(base_lines, rep_lines)
    # Threshold: >5 non-blank base lines deleted by at least one side signals
    # a substantial cleanup/refactor — enough to be dangerous for union rules.
    has_deletions = max(cur_del, rep_del) > 5

    return {
        "parent_has_deletions": has_deletions,
        "parent_current_deleted_count": cur_del,
        "parent_replayed_deleted_count": rep_del,
    }



def _own_base_text(unit: ConflictUnit) -> str:
    """The base a marker unit's sides are read against: the block's own
    base interior where the unit carries one, else the file's — a
    whole-file unit, or a marker that records no interior.

    The interior rides the unit two ways: ``marker_base_text``, the diff3
    section a diff3-style marker carries; else the base the diff3 refinement
    homed to the block (``diff3_refined``), which is where a merge-style
    marker has one. A narrower refinement rides in the frame of the lines
    it stripped (``refined_placement``), and the interior is its base put
    back in that frame. An interior the refinement found honestly empty is
    read as that — both sides added the block's lines — and not skipped for
    the file's.

    The file's base counts the file's entities where the sides count the
    block's; the count gates that fragment a base in parallel compare the
    two, and against the file's they never matched for a block inside a
    larger file."""
    own = getattr(unit, "marker_base_text", "") or ""
    if own:
        return own
    meta = getattr(unit, "structural_metadata", None) or {}
    refined = meta.get("diff3_refined")
    if isinstance(refined, dict) and refined.get("base") is not None:
        return reembed_in_placement(
            str(refined["base"]), meta.get("refined_placement"))
    return unit.base.text or ""


def _try_member_split_decline(
    unit: ConflictUnit, cur_text: str, rep_text: str, lang: str,
) -> list[ConflictUnit] | None:
    """S21.5 (sprint-21): at the entity splitter's decline paths, split at
    CLASS-MEMBER boundaries via the proportional sub-span infrastructure.

    The member-point count from the better-populated side determines the
    sub-unit count; spans are proportional over the marker region (the
    same conservative slot model the statement splitter uses). Fragments
    still oversized flow into the EXISTING statement splitter below
    (conflict_extractor's split ladder) — this function only rescues the
    decline class the sprint-19 P5 measurement identified. Access
    specifiers and order are preserved by construction (contiguous
    proportional spans, no reordering). Returns None when neither side
    has member points (caller keeps the original decline).
    """
    if unit.marker_span is None:
        return None
    cur_pts = _class_member_split_points(cur_text, lang)
    rep_pts = _class_member_split_points(rep_text, lang)
    # Preprocessor safety: the member points go through the same
    # conditional lift as the entity rungs' points. The #if line itself is
    # never a member point (preprocessor lines are skipped), but the
    # member that opens on the NEXT line is — the ordinary shape of a
    # platform-conditional member — and slicing there divides the
    # conditional across two sub-units. The point lifts to the #if line:
    # the sub-unit that starts there carries the whole conditional. A
    # side whose conditional opens on its first line loses every point
    # and declines (resolve as one block).
    if is_c_family(lang):
        if cur_pts:
            cur_pts = _hoist_points_out_of_conditionals(cur_text, cur_pts)
        if rep_pts:
            rep_pts = _hoist_points_out_of_conditionals(rep_text, rep_pts)
    n = max(len(cur_pts), len(rep_pts)) + 1
    if n < 2:
        return None
    start, end = unit.marker_span
    spans = _proportional_sub_spans(start, end, [1] * n)
    parent_meta = {
        k: v for k, v in unit.structural_metadata.items()
        if k.startswith("parent_")
    } or None
    # RR29-53: a TOP-LEVEL unit carries no parent_* keys at split
    # time, so the member-split sub-units never saw the nlohmann
    # guard (the deletion-heavy parent read as pure insertions; the
    # union family fired on fragments of a deletion refactor).
    # Compute the meta HERE — the entity path's fresh computation at
    # its own site stays the authority for its own sub-units.
    _fresh_meta = _compute_parent_deletion_meta(unit)
    if parent_meta is None:
        parent_meta = _fresh_meta
    else:
        parent_meta = {**_fresh_meta, **parent_meta}
    # RR-F-05: each sub-unit carries ITS member's texts — slice each side
    # at its own member points (the entity splitter's cur_kept/rep_kept
    # model), padding the shorter side's tail with "" (the empty_side
    # shape, resolved deterministically by the fork), and fragment-or-
    # empty the base instead of inheriting the parent's whole-file base
    # (the entity splitter's 3-way-vs-add/add rationale at _fragment_base).
    # The proportional spans are unchanged (the splice contract: cover the
    # parent range exactly, no gaps or overlaps).
    cur_chunks = _fragment_at_points(cur_text, cur_pts)
    rep_chunks = _fragment_at_points(rep_text, rep_pts)
    cur_chunks += [""] * (n - len(cur_chunks))
    rep_chunks += [""] * (n - len(rep_chunks))
    base_chunks = _fragment_base(
        _own_base_text(unit), lang, n, cur_pts, rep_pts,
        bool(cur_pts), bool(rep_pts),
    )
    base_chunks += [""] * (n - len(base_chunks))
    return [
        _build_sub_unit(
            unit, k, span,
            cur_chunks[k], rep_chunks[k], base_chunks[k], n,
            parent_meta=parent_meta,
        )
        for k, span in enumerate(spans)
    ]

_INITIALIZER_ROW_RE = re.compile(r"^\s*/\*\s*e[A-Z]\w*:\s*\*/")
_PP_SEAM_RE = re.compile(r"^\s*#\s*(?:if|ifdef|ifndef|endif|else)\b")


def _initializer_seam_points(text: str, language: str) -> list[int]:
    """D7 (s27): split seams inside generated initializer tables.

    Entity-boundary detection cannot fragment a `static const T name[] = {...}`
    body — it is ONE initializer, so a 400-line generated table (sqlite-0077's
    pragma table) has no interior entity boundaries and the split declined.
    The table's own row markers ARE safe seams: the `/* ePragTyp: */`-style
    generated-row comments and interior preprocessor conditionals both start
    complete entries. The seam pattern ALSO matches `#endif` and `#else`,
    which start nothing — the caller's conditional lift moves those points
    to the line where their conditional opens, where a boundary keeps the
    block whole. Returns 0-based line indices (excluding line 0).
    """
    if not is_c_family(language) or not text:
        return []
    return [
        i for i, ln in enumerate(text.split("\n"))
        if i > 0 and (_INITIALIZER_ROW_RE.match(ln) or _PP_SEAM_RE.match(ln))
    ]


def _pack_fragments(
    cur_frags: list[str], rep_frags: list[str], target_lines: int,
) -> tuple[list[str], list[str]]:
    """D7 (s27): greedily PACK many small fragments into ~target-line chunks.

    _merge_tiny_fragments REMOVES fragments below the floor — it cannot build
    target-size chunks from 1-2-line pieces (the generated-table seam case:
    300 row fragments absorbed into ONE 469-line survivor, defeating the
    split). Packing accumulates adjacent fragments until the chunk reaches
    ``target_lines``; the final chunk absorbs the remainder. Sides stay
    slot-aligned.
    """
    def _nblank(x: str) -> int:
        return sum(1 for ln in x.split("\n") if ln.strip())

    cur_out: list[str] = []
    rep_out: list[str] = []
    buf_c: list[str] = []
    buf_r: list[str] = []
    for c, r in zip(cur_frags, rep_frags):
        buf_c.append(c)
        buf_r.append(r)
        # FU-RR-F05-REVIEW: the chunk flushes when EITHER side reaches the
        # target. The old cur-only condition collapsed a broadcast-EMPTY
        # current side (the mirror lopsided shape — cur all-empty, the
        # replayed side carrying the content, the corpus census's DOMINANT
        # giant direction 0-vs-241) into ONE giant chunk and the split
        # declined below the <2-fragments gate; a chunk is as large as its
        # LARGEST side, so either side's content drives the flush.
        if (_nblank("\n".join(buf_c)) >= target_lines
                or _nblank("\n".join(buf_r)) >= target_lines):
            cur_out.append("\n".join(buf_c))
            rep_out.append("\n".join(buf_r))
            buf_c, buf_r = [], []
    if buf_c:
        if cur_out and max(_nblank("\n".join(buf_c)),
                           _nblank("\n".join(buf_r))) < target_lines // 3:
            # a tiny tail absorbs into the last chunk
            cur_out[-1] = cur_out[-1] + "\n" + "\n".join(buf_c)
            rep_out[-1] = rep_out[-1] + "\n" + "\n".join(buf_r)
        else:
            cur_out.append("\n".join(buf_c))
            rep_out.append("\n".join(buf_r))
    return cur_out, rep_out


def _split_unit_at_entities(
    unit: ConflictUnit,
    *,
    min_region_lines: int = 40,
    min_sub_lines: int = 8,
) -> list[ConflictUnit]:
    """Split ``unit`` at top-level entity boundaries, or ``[unit]`` if not viable.

    Model
    -----
    The marker block's two side texts (current, replayed) each contain the same
    logical entities (func_a, func_b, ...) but at *different* absolute line
    offsets within their own text. So entity boundaries are found by parsing
    each side IN ISOLATION. The marker block's worktree line range
    ``[start, end]`` is partitioned into N sub-spans (the "slots" the splice
    writes into); each side is sliced into N fragments at its own entity
    boundaries, and the i-th fragment of each side becomes the i-th sub-unit's
    sides. Because both sides carry the same entity order, the fragments align.

    The sub-spans are sized proportionally to the CURRENT side's fragment sizes
    so a sub-unit's worktree slot roughly matches the content it resolves. The
    splice only uses ``(marker_span, resolved_text)`` — the side texts are for
    the prompt — so exact slot/content alignment is not required for splice
    correctness, only non-overlapping partition of ``[start, end]``.

    FU-RR-F05: when NEITHER side carries entity boundaries (the oversized
    single-entity giant), statement boundaries at the structured side's own
    top level (side-text coordinates) are the FALLBACK point source —
    lopsided-only (both-sided statement lists have no alignment guarantee);
    the lopsided broadcast machinery below then runs unchanged.

    Returns ``[unit]`` (unchanged) when: the region is below
    ``min_region_lines``, no interior entity boundary exists, fewer than 2 viable
    fragments remain, or any defensive check fails. Best-effort; never blocks
    resolution.
    """
    try:
        start, end = unit.marker_span  # type: ignore[misc]
    except (TypeError, ValueError):
        return [unit]
    region_lines = end - start + 1
    if region_lines < min_region_lines:
        return [unit]

    worktree = unit.original_worktree_text
    wt_lines = worktree.split("\n")
    if start < 0 or end >= len(wt_lines) or start > end:
        return [unit]

    lang = unit.language or ""
    cur_text = unit.current.text or ""
    rep_text = unit.replayed.text or ""

    # Find entity boundaries on each side independently.
    cur_pts = _side_entity_split_points(cur_text, lang)
    rep_pts = _side_entity_split_points(rep_text, lang)
    # D7 (s27): for oversized C sides, add the generated-table seams —
    # entity boundaries alone cannot fragment initializer bodies. Gated on
    # the larger SIDE's content (what actually needs the window), not the
    # worktree span (padding inflates it).
    _side_lines = max(len((cur_text or "").splitlines()),
                      len((rep_text or "").splitlines()))
    # The oversized-side class threshold: ONE number, read at this seam
    # gate and at the merge floor further down, so the two cannot split
    # the class between them.
    _oversized_at = 200
    if _side_lines > _oversized_at and is_c_family(lang):
        # RR5-26: SYMMETRICALLY — the gate watches the larger SIDE
        # (either side may carry the oversized table), but the seams
        # were minted for cur_pts only: a REPLAYED-side initializer
        # stayed unsplit (the split declined structureless), and
        # both-sides initializers hit the count-mismatch decline
        # through pure asymmetry. Both sides get their own seams.
        cur_pts = sorted(set(cur_pts) | set(_initializer_seam_points(cur_text, lang)))
        rep_pts = sorted(set(rep_pts) | set(_initializer_seam_points(rep_text, lang)))
    # FU-RR-F05: the statement-level FALLBACK point source. The oversized
    # single-entity giant (zero interior entity boundaries on either side
    # — the corpus census: 117 of 460 oversized regions; one side carries
    # a 241-line function body) previously fell to the decline branch and
    # resolved as one huge block. Statement boundaries at the side's OWN
    # top level (side-text coordinates) become the structured side's
    # points; the existing lopsided machinery (the continuation guard,
    # the broadcast, the tiny-fragment merge/packing) runs unchanged
    # below. LOPSIDED-ONLY by design: when BOTH sides carry statement
    # points the two lists have no alignment guarantee (statements in
    # divergent bodies are unrelated — entity splits align same-named
    # entities, statements have no names), so the unit stays whole.
    if not cur_pts and not rep_pts:
        _scur = _statement_split_points_side(cur_text, lang)
        _srep = _statement_split_points_side(rep_text, lang)
        if _scur and not _srep:
            cur_pts = _scur
        elif _srep and not _scur:
            rep_pts = _srep

    # All three point sources have met: the entity points were lifted out
    # of conditionals inside _side_entity_split_points, but the seams and
    # the statement fallback were unioned in after that lift ran. Run the
    # lift on the FINAL lists so a seam on a #endif line (or a row inside
    # an #if block) lands on the line where its conditional opens and no
    # cut can divide a conditional across two sub-units. A list that
    # loses every point here leaves the split to decline (resolve as one
    # block), the safe direction.
    if is_c_family(lang):
        if cur_pts:
            cur_pts = _hoist_points_out_of_conditionals(cur_text, cur_pts)
        if rep_pts:
            rep_pts = _hoist_points_out_of_conditionals(rep_text, rep_pts)

    # A side "carries structure" when it has interior entity boundaries we can
    # split on. The side WITH structure drives the fragment count; the other is
    # sliced to match (empty when it has no entities — the lopsided-add case
    # where one side added N functions and the other is a stale comment/deletion).
    cur_has_struct = bool(cur_pts)
    rep_has_struct = bool(rep_pts)

    _broadcasted = False
    # RR29-64: the side FRAGMENTED AT ITS OWN entity points is the
    # structure-carrying decider — the broadcast side's fragments past
    # the first are empty by construction, so seeding the tiny-merge
    # from it collapses the split back into packed chunks (the
    # sqlite-0077 class loses per-entity granularity).
    _frag_side = "both"
    if cur_has_struct and rep_has_struct:
        # Symmetric conflict: both sides carry the entities. They must agree on
        # the entity count for the fragments to align — a mismatch means the two
        # sides genuinely disagree on structure (a rename, an add/remove), and
        # splitting would mis-align the sides. Decline; resolve as one block.
        if len(rep_pts) != len(cur_pts):
            # D7 (s27): a grossly asymmetric entity count with a small
            # other side is the GENERATED-CONTENT lopsided shape
            # (sqlite-0077: 45 pragma-table entries vs a 7-line
            # #include replacement). The strict decline left the whole
            # 469-line block unsplit and its prompt oversized (13.5K >
            # 8K window). When one side dominates BOTH in fragments (>=3x)
            # and lines (>=3x), split the dominant side and broadcast the
            # small one (continuation-guarded); only genuine symmetric
            # structural disagreements still decline.
            _cur_lines = len((cur_text or "").splitlines()) or 1
            _rep_lines = len((rep_text or "").splitlines()) or 1
            if (len(cur_pts) >= 3 * max(1, len(rep_pts))
                    and _cur_lines >= 3 * _rep_lines
                    and not _is_continuation_shaped(rep_text, lang)):
                cur_frags = _fragment_at_points(cur_text, cur_pts)
                rep_frags = _broadcast_fragment(rep_text, len(cur_frags))
                _broadcasted = True
                _frag_side = "cur"
            elif (len(rep_pts) >= 3 * max(1, len(cur_pts))
                    and _rep_lines >= 3 * _cur_lines
                    and not _is_continuation_shaped(cur_text, lang)):
                rep_frags = _fragment_at_points(rep_text, rep_pts)
                cur_frags = _broadcast_fragment(cur_text, len(rep_frags))
                _broadcasted = True
                _frag_side = "rep"
            else:
                return [unit]
        else:
            cur_frags = _fragment_at_points(cur_text, cur_pts)
            rep_frags = _fragment_at_points(rep_text, rep_pts)
    elif cur_has_struct and not rep_has_struct:
        # Lopsided add: current carries the entities, replayed does not. Split
        # CURRENT at its entity boundaries; replayed is the single fragment it
        # already is, broadcast across the same fragment count. But when the
        # no-structure side is CONTINUATION-shaped (it begins a `case`/
        # `default:` label, or opens by closing a construct from above —
        # mid-switch fragments, observed on sqlite-0029), its content is not a
        # leading blob: broadcasting it into the first fragment splices switch
        # cases before the switch opens, and the splice ends with unbalanced
        # braces the whole-file repair can't attribute. Decline; the block
        # resolves as one unit.
        if _is_continuation_shaped(rep_text, lang):
            return [unit]
        cur_frags = _fragment_at_points(cur_text, cur_pts)
        rep_frags = _broadcast_fragment(rep_text, len(cur_frags))
        _broadcasted = True
        _frag_side = "cur"
    elif rep_has_struct and not cur_has_struct:
        # Lopsided add (mirror): replayed carries the entities. Split REPLAYED;
        # current is broadcast across the same count. Same continuation guard,
        # mirrored.
        if _is_continuation_shaped(cur_text, lang):
            return [unit]
        rep_frags = _fragment_at_points(rep_text, rep_pts)
        cur_frags = _broadcast_fragment(cur_text, len(rep_frags))
        _broadcasted = True
        _frag_side = "rep"
    else:
        # Neither side has interior entity boundaries — nothing useful to
        # split at the entity level. Sprint-19 P5 (journal-only): when the
        # region is dominated by a C++ class with member-function
        # boundaries, measure what a depth-2 split would produce and stamp
        # it on the unit for the oversized-skip journal.
        _stamp_class_member_candidate(unit, cur_text, rep_text, lang,
                                      "no_top_level_boundary")
        _ms = _try_member_split_decline(unit, cur_text, rep_text, lang)
        if _ms:
            return _ms
        return [unit]

    # Defensive parity: fragments must align in count.
    if len(cur_frags) != len(rep_frags) or len(cur_frags) < 2:
        return [unit]

    # Drop fragments smaller than min_sub_lines on BOTH sides (a fragment that
    # is tiny in both sides carries no real content). Merge such a fragment into
    # its predecessor. Build the keep-mask over the fragment list.
    # D7 (s27): for OVERSIZED regions the tiny fragments ARE the content —
    # generated tables (sqlite-0077: 45 pragma entries of ~3 lines) merged
    # back into 2 mega-fragments, defeating the split's purpose (the prompt
    # stayed 13.5K tokens over the 8K window). Below the merge floor only
    # when the region is small enough to need merging.
    _eff_min_sub = (min_sub_lines if _side_lines < _oversized_at
                    else max(4, _side_lines // 12))
    _decider = _frag_side if _broadcasted else "both"
    # TRIAL-R39 (D, the live verification run): in the empty-side shape a
    # fragment the base names (a deletion candidate) and one it lacks (an
    # addition) resolve OPPOSITELY — the merge floor glued the 13-line
    # dead replaceChildren to the tiny new writeJSON methods, and the
    # model's whole-block keep/drop could only resurrect or lose code.
    # Absorption never crosses that line.
    _barrier = None
    _base_txt = _own_base_text(unit)
    if (_base_txt.strip() and bool(cur_pts) != bool(rep_pts)
            and _other_side_defines_none(
                rep_text if cur_pts else cur_text, lang,
                cur_frags if cur_pts else rep_frags)):
        _kinds = _name_aligned_base(
            _base_txt, lang, cur_frags if cur_pts else rep_frags)
        if _kinds is not None:
            _barrier = [i > 0 and bool(_kinds[i].strip())
                        != bool(_kinds[i - 1].strip())
                        for i in range(len(_kinds))]
    keep = _merge_tiny_fragments(
        cur_frags, rep_frags, _eff_min_sub, decider=_decider,
        barrier=_barrier)
    _packed = False
    if sum(keep) < 2 or len(cur_frags) > 3 * max(
            2, _side_lines // max(1, _eff_min_sub)):
        # Seam-heavy OR merge-degenerate (every fragment below the floor —
        # the removal-pass absorbs all into one survivor): packing BUILDS
        # target-size chunks instead.
        cur_frags, rep_frags = _pack_fragments(
            cur_frags, rep_frags, _eff_min_sub)
        keep = [True] * len(cur_frags)
        _packed = True
    if sum(keep) < 2:
        _stamp_class_member_candidate(unit, cur_text, rep_text, lang,
                                      "fragments_below_min_sub_lines")
        _ms = _try_member_split_decline(unit, cur_text, rep_text, lang)
        if _ms:
            return _ms
        return [unit]
    # Re-extract the kept fragments (merging absorbed ones' text).
    cur_kept, rep_kept = _apply_keep(cur_frags, rep_frags, keep)

    n_subs = len(cur_kept)
    if n_subs < 2:
        return [unit]

    # Partition the worktree line range [start, end] into n_subs contiguous,
    # non-overlapping sub-spans sized proportionally to the NON-EMPTY side's kept
    # fragment line counts. This is the splice contract: the sub-spans must
    # cover [start, end] exactly with no gaps or overlaps.
    weights = [
        max(len(c.split("\n")), len(r.split("\n"))) for c, r in zip(cur_kept, rep_kept)
    ]
    sub_spans = _proportional_sub_spans(start, end, weights)

    # The base side: the parent's base is usually the WHOLE merge-base file, not
    # a hunk. Inheriting it verbatim breaks the deterministic cascade — a sub-
    # unit with empty current + one replayed function would look like a
    # base-vs-replayed conflict against a 300K-char base and be declined by the
    # structural resolver (which then forces a model call the reviewers expected
    # to be free). So we do NOT inherit the whole-file base. Instead:
    #   - If the parent base has the SAME entity count at its own boundaries, we
    #     fragment it in parallel (a true 3-way modify at the entity level).
    #   - Otherwise the sub-unit base is empty — a pure add/add at the entity
    #     level, which the structural resolver's one-sided rule resolves with
    #     zero model calls (exactly the "free" resolution the design intends).
    # R29-F1 (RR29-51): the base is fragmented at ITS OWN entity
    # boundaries and REGROUPED through the SAME keep-mask the sides
    # went through — the old _fragment_base gate compared the base's
    # own point count to the POST-merge n_subs (a quantity the base
    # cannot influence), so ANY tiny-fragment absorption (the ≤7-line
    # shared getter — near-universal at the oversized merge floor) or
    # packing degraded the base to empty and every sub-unit mis-keyed
    # add/add (the free one_sided_change win lost; base-relative
    # calibration rules skewed). The PACKED degenerate class keeps
    # today's empty base (packing derives chunk boundaries from the
    # DECIDER side's sizes; the base has no faithful regrouping
    # there) — conservative, and not the victim class.
    base_kept = None
    # the block's own base where the unit carries one: the count gate
    # below compares the base's entity count with the sides', and the
    # file's is the file's
    _base_txt = _own_base_text(unit)
    if (not _packed and _base_txt.strip()
            and len(cur_pts) == len(rep_pts)):
        _base_pts = _side_entity_split_points(_base_txt, lang)
        if len(_base_pts) == len(cur_pts):
            _base_frags = _fragment_at_points(_base_txt, _base_pts)
            # RR31-09/RR32-31: gate on the FRAGMENT counts AFTER the
            # point filtering — _fragment_at_points drops points at
            # 0/EOF, so an EOF-minted point kept the POINT-count
            # comparison green while the fragments numbered fewer.
            # RR32-31: the gate is EXACT against the keep-mask —
            # _apply_keep enumerates keep only: a SHORT base list
            # IndexErrors (the n_subs guard missed len(keep) >
            # n_subs after absorption), a LONG base list silently
            # truncates the tail base fragments out of every
            # sub-unit. A full regroup has exactly points+1
            # fragments, one per keep leg.
            if (len(_base_frags) == len(_base_pts) + 1
                    and len(_base_frags) == len(keep)):
                base_kept, _ = _apply_keep(_base_frags, _base_frags, keep)
                if len(base_kept) != n_subs:
                    base_kept = None
    if base_kept is None:
        base_kept = _fragment_base(
            _base_txt, lang, n_subs, cur_pts, rep_pts,
            cur_has_struct, rep_has_struct)
    parent_meta_extra: dict = {}
    # TRIAL-R39 (D): a lopsided split whose other side is EMPTY keys every
    # fragment add/add (empty base) — true for NEW entities, but in the
    # delete-vs-rewrite shape (clickhouse-0013: current deleted
    # replaceChildren/transform; replayed kept them and added the JSON
    # methods) the dead code read as new to the model and to the free
    # one-sided rule. Same-named base entities give those fragments their
    # true base (delete_side then honors the deletion); new entities keep
    # "". Gated on the empty side: a non-empty unstructured side is
    # broadcast into fragment 0, and slicing the base would mint false
    # deletions in every later fragment.
    if (not any(b.strip() for b in base_kept) and _base_txt.strip()
            and cur_has_struct != rep_has_struct
            and _other_side_defines_none(
                rep_text if cur_has_struct else cur_text, lang,
                cur_kept if cur_has_struct else rep_kept)):
        _named = _name_aligned_base(
            _base_txt, lang, cur_kept if cur_has_struct else rep_kept)
        if _named is not None:
            base_kept = _named
            parent_meta_extra = {"base_named": True}

    # Parent-aware deletion context: compute the parent's deletion map once,
    # then stamp it on every sub-unit. This lets downstream rules (insertion_
    # union, source_portfolio, asymmetry detection) make parent-aware decisions
    # instead of relying on the sub-unit fragment's own (misleading) side ratio.
    # A sub-unit fragment can look like a pure insertion even when the parent
    # had one side deleting 100+ base lines (a refactor). Without this context,
    # insertion_union/source_portfolio produce Frankenstein merges.
    parent_meta = _compute_parent_deletion_meta(unit)
    if parent_meta_extra:
        parent_meta = {**(parent_meta or {}), **parent_meta_extra}

    sub_units: list[ConflictUnit] = []
    for k in range(n_subs):
        sub_units.append(
            _build_sub_unit(
                unit, k, sub_spans[k], cur_kept[k], rep_kept[k], base_kept[k], n_subs,
                parent_meta=parent_meta,
            )
        )
    return sub_units


def _statement_split_points_side(
    side_text: str, language: str, *, max_lines: int = 80, min_splits: int = 3,
) -> list[int]:
    """FU-RR-F05: statement-level split points in SIDE-TEXT coordinates.

    The oversized single-entity giant (one side carrying a 100+-line
    function body with zero interior entity boundaries — the corpus
    census: 117 of 460 oversized regions, e.g. a 241-line one-sided
    body) needs statement boundaries. The old worktree-coordinate finder
    (removed — dead since birth, and its marker-region indices had no
    mapping into either side's text) is rebuilt here on the side's OWN
    text: a point is the 0-based side-relative line index at which the
    NEXT fragment starts (the ``_fragment_at_points`` convention), taken
    after each ``;``-terminated statement at the side's SHALLOWEST
    statement depth (the shallowest depth at which any ``;``-line ends —
    robust to both entry shapes: a side beginning at the function
    signature and one beginning mid-body). Strings and comments are
    MASKED before the scan (the length-preserving blanker — RR-N-59's
    law: indices transfer), so a ``;`` inside either never mints a point.

    Returns [] below ``max_lines`` non-blank lines or under ``min_splits``
    points (the caller treats [] as no structure).
    """
    if language not in ("c", "cpp", "c++", "cc", "cxx", "hpp", "h"):
        return []
    lines = (side_text or "").split("\n")
    if sum(1 for ln in lines if ln.strip()) <= max_lines:
        return []
    try:
        from capybase.adapters.string_lexer import blank_strings_and_comments
        masked = blank_strings_and_comments(side_text, language)
    except Exception:  # noqa: BLE001 — unmaskable text carries no safe points
        return []
    mlines = masked.split("\n")
    # Per-line ENDING brace depth. The statements' level is the SHALLOWEST
    # depth at which ;-terminated lines end — not the global minimum (a
    # function's CLOSING brace line ends below every statement, which
    # would sink the level past where any statement lives; and sides
    # beginning mid-body sit at side-relative 0). Robust to both entry
    # shapes: a side beginning at the signature (statements end at 1) and
    # one beginning mid-body (statements end at 0).
    depths: list[int] = []
    d = 0
    # RR21-51: preprocessor conditionals are brace-NEUTRAL for depth
    # — the two arms of #if/#else are ALTERNATIVES (one compiles),
    # but raw counting credits both arms' braces against the shared
    # tail, permanently skewing depth (+1 per unbalanced pair) and
    # minting no split points for the rest of the side (probe: a
    # 70-line side with one #ifdef pair segmented only up to the
    # directive). The BLUEPRINT'S OWN FIX (directive lines neutral)
    # is INEFFECTIVE for its worked example — the braces sit on the
    # arms' CODE lines ('if (h) {'), not the '#' lines; the arms
    # themselves must be handled. Law: directive lines are neutral,
    # and only the FIRST arm of a conditional counts (the skipped
    # #else/#elif arm is brace-neutral too) — first-arm-wins is an
    # approximation, but strictly better than crediting both arms.
    _PP_IF = re.compile(r"#\s*(?:if|ifdef|ifndef)\b")
    _PP_ELSE = re.compile(r"#\s*(?:el(?:se|if))\b")
    _PP_ENDIF = re.compile(r"#\s*endif\b")
    pp_skip = 0          # >0: inside a skipped alternative arm
    for ln in mlines:
        s = ln.strip()
        if s.startswith("#"):
            if _PP_IF.match(s):
                if pp_skip:
                    pp_skip += 1        # nested conditional in a dead arm
            elif _PP_ELSE.match(s):
                if pp_skip == 0:
                    pp_skip = 1         # the live arm ended; skip the rest
            elif _PP_ENDIF.match(s):
                if pp_skip:
                    pp_skip -= 1
            depths.append(d)            # directive lines: neutral
            continue
        if pp_skip:
            depths.append(d)            # dead arm: brace-neutral
            continue
        d += ln.count("{") - ln.count("}")
        depths.append(d)
    non_blank = [i for i, ln in enumerate(lines) if ln.strip()]
    # RR4-19: the ;-termination scan reads the MASKED lines (indices
    # transfer 1:1) — a comment or string literal ending in ';' is not
    # a statement terminator, and the raw scan minted false split
    # points on exactly those (the docstring always claimed this law).
    stmt = [i for i in non_blank if mlines[i].rstrip().endswith(";")]
    if not stmt:
        return []
    top = min(depths[i] for i in stmt)
    points: list[int] = []
    for i in stmt:
        start_d = depths[i - 1] if i > 0 else 0
        if start_d == top and depths[i] == top:
            # the next non-blank line is the next fragment's start —
            # EXCEPT a closer: a `}`-starting line (the function's own
            # closing brace after the final statement) is not a
            # fragment start; the closer rides with the last statement.
            nxt = next(
                (j for j in non_blank
                 if j > i and not lines[j].lstrip().startswith("}")),
                None)
            if nxt is not None:
                points.append(nxt)
    if len(points) < min_splits:
        return []
    return points


_DECL_SKIP_RE = re.compile(r"^\s*(?:#\[|#!\[|@|//|/\*|\*|$)")
_DECL_QUALIFIER_RE = re.compile(
    r"^(?:pub(?:\([^)]*\))?|export|public|private|protected|static|async|"
    r"unsafe|const|default|extern(?:\s+\"[^\"]*\")?|inline|virtual|"
    r"template\s*<[^>]*>)\s+")


def _decl_keyword(lines: list[str], span: tuple[int, int]) -> str:
    """The declaration keyword of a unit (`struct`, `impl`, `fn`, `class`,
    `enum`, ...): the first identifier of its first non-attribute line
    after visibility/storage qualifiers. "" when none is found."""
    for ln in lines[span[0]:span[1] + 1]:
        if _DECL_SKIP_RE.match(ln):
            continue
        s = ln.strip()
        while True:
            m = _DECL_QUALIFIER_RE.match(s)
            if not m:
                break
            s = s[m.end():]
        m = re.match(r"[A-Za-z_]\w*", s)
        return m.group(0) if m else ""
    return ""


def _name_aligned_base(base_text: str, language: str,
                       frags: list[str]) -> list[str] | None:
    """Each fragment's base slice: the base's SAME-NAMED entities, in base
    order, framed by the fragment's own leading/trailing blank lines (the
    3-way classification compares exact lines). A name the base lacks — or
    carries more than once (no honest pick) — contributes nothing; None
    when no fragment matched (the empty-base default stands)."""
    try:
        from capybase.adapters import abstract_parser
    except Exception:  # noqa: BLE001
        return None
    ir = abstract_parser.parse_file(base_text, language=language)
    if ir is None or ir.parse_confidence == 0.0:
        return None
    base_lines = base_text.split("\n")
    # TRIAL-R41 fix 8: identity is (name, declaration keyword) — Rust's
    # `struct Scheduler` and `impl Scheduler` share a name (tikv-0015:
    # the impl fragment was handed the struct as its base)
    spans: dict[tuple[str, str], list[tuple[int, int]]] = {}
    for u in abstract_parser.all_units_flat(ir):
        if u.name:
            spans.setdefault(
                (u.name, _decl_keyword(base_lines, u.span)), []).append(u.span)
    out: list[str] = []
    for frag in frags:
        fir = abstract_parser.parse_file(frag, language=language)
        fl_lines = frag.split("\n")
        keys = [(u.name, _decl_keyword(fl_lines, u.span))
                for u in (fir.units if fir else []) if u.name]
        hits = sorted({spans[k][0] for k in keys
                       if len(spans.get(k, ())) == 1})
        if not hits:
            out.append("")
            continue
        body = "\n".join("\n".join(base_lines[a:b + 1]) for a, b in hits)
        fl = frag.split("\n")
        lead = next((i for i, l in enumerate(fl) if l.strip()), 0)
        tail = next((i for i, l in enumerate(reversed(fl)) if l.strip()), 0)
        out.append("\n" * lead + body + "\n" * tail)
    return out if any(out) else None


def _other_side_defines_none(other_text: str, language: str,
                             frags: list[str]) -> bool:
    """TRIAL-R41 fix 8: the empty-side name alignment's guard, widened.
    The unstructured side is broadcast into fragment 0; aligning the
    base by name then reads every later fragment as DELETED by that side
    — false only when the side still carries those entities in a form
    the splitter could not cut. True when the side is empty, or when it
    DEFINES none of the names the fragments carry (imports never count:
    tikv-0015's `pub use self::planner::Planner;` re-exports the
    moved type — it defines nothing here)."""
    if not (other_text or "").strip():
        return True
    try:
        from capybase.adapters import abstract_parser
    except Exception:  # noqa: BLE001
        return False
    ir = abstract_parser.parse_file(other_text, language=language)
    if ir is None or ir.parse_confidence == 0.0:
        return False
    defined = {u.name for u in abstract_parser.all_units_flat(ir)
               if u.name and u.kind != abstract_parser.KIND_MODULE_STMT}
    names = set()
    for frag in frags:
        fir = abstract_parser.parse_file(frag, language=language)
        names |= {u.name for u in (fir.units if fir else []) if u.name}
    return not (defined & names)


def _fragment_base(
    base_text: str,
    language: str,
    n_subs: int,
    cur_pts: list[int],
    rep_pts: list[int],
    cur_has_struct: bool,
    rep_has_struct: bool,
) -> list[str]:
    """Derive each sub-unit's base text for correct 3-way vs add/add semantics.

    The parent base is usually the whole merge-base file. Inheriting it verbatim
    makes a one-sided-addition sub-unit look like a base-vs-side conflict and
    defeats the deterministic cascade. Instead:

    * When the conflict is SYMMETRIC (both sides carry the same entities) AND
      the base also has the same entity count, fragment the base in parallel so
      each sub-unit is a true 3-way modify at the entity level.
    * Otherwise (lopsided add, or base entity count disagrees) return ``n_subs``
      empty strings — each sub-unit is a pure add/add at the entity level, which
      the structural resolver's one-sided rule resolves with zero model calls.

    The whole-file base remains accessible via ``original_worktree_text`` for
    the prompt builder's anchor-based localization if ever needed.
    """
    if not base_text or not base_text.strip():
        return [""] * n_subs
    # Only attempt parallel base fragmentation for symmetric conflicts.
    if not (cur_has_struct and rep_has_struct):
        return [""] * n_subs
    base_pts = _side_entity_split_points(base_text, language)
    # Require the base to agree on entity count with the sides; else the base
    # is structurally different (e.g. the entities are new) -> treat as add/add.
    if len(base_pts) != len(cur_pts) or len(base_pts) + 1 != n_subs:
        return [""] * n_subs
    frags = _fragment_at_points(base_text, base_pts)
    # Defensive length guard.
    if len(frags) != n_subs:
        return [""] * n_subs
    return frags


def _fragment_at_points(text: str, points: list[int]) -> list[str]:
    """Split ``text`` into fragments at the given 0-based content line offsets.

    ``points`` are the interior start lines; fragment i covers the lines from
    the previous point (or 0) up to the line before the next point (or EOF).
    """
    if not text:
        return [""]
    lines = text.split("\n")
    bounds = [0] + [p for p in points if 0 < p < len(lines)] + [len(lines)]
    frags: list[str] = []
    for i in range(len(bounds) - 1):
        lo, hi = bounds[i], bounds[i + 1]
        frags.append("\n".join(lines[lo:hi]))
    return frags


def _broadcast_fragment(text: str, n: int) -> list[str]:
    """Place ``text`` in the FIRST of ``n`` aligned fragments; the rest are empty.

    Used in the lopsided-add case: the no-structure side (e.g. a stale comment
    or a deletion marker) precedes the first entity the other side added, so its
    entire content belongs to the leading fragment. The remaining fragments map
    to entities this side does not carry, so they are empty. If ``n <= 0``,
    returns ``[""]``.
    """
    if n <= 0:
        return [""]
    return [text or ""] + [""] * (n - 1)


def _merge_tiny_fragments(
    cur_frags: list[str], rep_frags: list[str], min_sub_lines: int,
    *, decider: str = "both", barrier: list[bool] | None = None,
) -> list[bool]:
    """Return a keep-mask merging tiny fragments into their predecessors.

    A fragment is "tiny" when the deciding side(s) have fewer than
    ``min_sub_lines`` non-blank lines. ``decider`` selects: "both" (the
    symmetric case — a fragment must be tiny in both sides to absorb) or
    "cur"/"rep" (the lopsided broadcast case — the OTHER side's fragments
    are empty BY CONSTRUCTION, so the structure-carrying side decides
    alone; using "both" there absorbed the whole split into one survivor).
    Absorbed fragments join the preceding kept fragment. The first
    fragment is always kept.
    """
    def _nblank(s: str) -> int:
        return sum(1 for ln in s.split("\n") if ln.strip())

    keep = [True] * len(cur_frags)
    for i in range(1, len(cur_frags)):
        _cur_tiny = _nblank(cur_frags[i]) < min_sub_lines
        _rep_tiny = _nblank(rep_frags[i]) < min_sub_lines
        tiny = ((_cur_tiny and _rep_tiny) if decider == "both"
                else (_cur_tiny if decider == "cur" else _rep_tiny))
        if tiny and not (barrier and barrier[i]):
            keep[i] = False  # absorb into predecessor
    return keep


def _apply_keep(
    cur_frags: list[str], rep_frags: list[str], keep: list[bool]
) -> tuple[list[str], list[str]]:
    """Apply a keep-mask, concatenating absorbed fragments into their predecessor."""
    cur_out: list[str] = []
    rep_out: list[str] = []
    for i, k in enumerate(keep):
        if k:
            cur_out.append(cur_frags[i])
            rep_out.append(rep_frags[i])
        else:
            # absorb into the last kept
            cur_out[-1] = cur_out[-1] + "\n" + cur_frags[i] if cur_out else cur_frags[i]
            rep_out[-1] = rep_out[-1] + "\n" + rep_frags[i] if rep_out else rep_frags[i]
    return cur_out, rep_out


def _proportional_sub_spans(
    block_start: int, block_end: int, weights: list[int]
) -> list[tuple[int, int]]:
    """Partition ``[block_start, block_end]`` into contiguous sub-spans by weight.

    ``weights[i]`` sizes the i-th sub-span (line count). Weights <= 0 are
    treated as 1 so every sub-span ASKS for at least one line. The spans tile
    the block exactly with no gaps or overlaps (any remainder from integer
    rounding goes into the last span). RR39-44: when the weights demand more
    sub-spans than the region has lines, the unseat-able spans come back
    EMPTY (lo == hi + 1) — never inverted, never outside the region.
    """
    total = block_end - block_start + 1
    n = len(weights)
    w = [max(1, x) for x in weights]
    wsum = sum(w)
    spans: list[tuple[int, int]] = []
    cursor = block_start
    for i, wi in enumerate(w):
        if i == n - 1:
            lo, hi = cursor, block_end
        else:
            size = max(1, round(total * wi / wsum))
            hi = min(block_end, cursor + size - 1)
            lo = cursor
        spans.append((lo, hi))
        cursor = hi + 1
    # Defensive: if rounding pushed cursor past block_end, clamp earlier spans.
    # Re-walk to guarantee exact tiling.
    spans2: list[tuple[int, int]] = []
    c = block_start
    for i in range(n):
        if i == n - 1:
            spans2.append((c, block_end))
        else:
            hi = spans[i][1]
            if hi >= block_end:
                # collapse the rest into remaining; but we want exactly n spans.
                hi = c
            spans2.append((c, hi))
            c = hi + 1
    # Final guarantee: force exact contiguous tiling regardless of
    # rounding. RR39-44: the room clamp's floor is 0, never 1 — the
    # old max(1, ...) ran BEFORE the min and defeated it (the report's
    # probe, 4 weights on 1 line, minted (0, -2) and (-1, -1): spans
    # INVERTED and outside the region, silently shredding the splice
    # contract's "cover [start, end] exactly, no gaps or overlaps").
    # A sub-span the region cannot seat comes back EMPTY (lo == hi+1):
    # the tiling stays contiguous, inside [block_start, block_end],
    # with no gaps and no overlaps, and the last span never inverts.
    fixed: list[tuple[int, int]] = []
    c = block_start
    for i in range(n):
        if i == n - 1:
            if c <= block_end:
                fixed.append((c, block_end))
            else:
                fixed.append((block_end + 1, block_end))  # empty tail
            break
        # size from original proportional intent, clamped to the room
        # this span must leave for the spans after it (floor 0)
        size = max(1, spans2[i][1] - spans2[i][0] + 1)
        size = min(size, block_end - c - (n - 1 - i) + 1)
        if size <= 0:
            fixed.append((c, c - 1))  # empty: the region seats no more
        else:
            fixed.append((c, c + size - 1))
            c = c + size
    return fixed




def _unit_side_texts(unit: "ConflictUnit") -> tuple[str, str, str]:
    """RR39-34/43 (RF-783): the side texts at the grain the consumer
    rules use — the diff3-refined triple when present (the RR32-08
    law: marker units bind the WHOLE-FILE base with block-region
    sides, and whole-file-grain diffs over that mismatch count every
    base line the block lacks as changed), else the raw sides.
    Returns ``(current, base, replayed)``."""
    _ref = unit.refined_sides
    if _ref is not None:
        return _ref[0], _ref[1], _ref[2]
    return (unit.current.text or "", unit.base.text or "",
            unit.replayed.text or "")


def _merge_direction_of(unit: "ConflictUnit") -> dict[str, object]:
    """:func:`merge_intent.direction` over the unit's texts, as the stash
    and the classifier's feature both read it.

    A top-level marker unit with no matched refinement carries the whole
    stage-1 blob as its base beside its two arms. Measured against a file,
    an arm whose every line stands somewhere in that file reads ``deleted``
    — it lacks the other lines — so a block one side blanked and the other
    kept came out ``delete_delete``: "both sides deleted this block (no
    ambiguity)", in the prompt and in the escalation bundle, beside a
    visible side. The kept arm did not delete the block. Whether it kept,
    trimmed or reordered it is not known at this grain, so its own label
    is left out; the shape is the modify/delete it is. Split sub-units
    carry a base of their own and whole-file units their own sides: both
    are classified as they stand.
    """
    cur, base, rep = _unit_side_texts(unit)
    d = direction(base, cur, rep)
    cur_blank = not cur.strip()
    rep_blank = not rep.strip()
    if (unit.marker_span is None
            or unit.refined_sides is not None
            or "parent_unit_id" in (unit.structural_metadata or {})
            or d.kind != "delete_delete"
            or cur_blank == rep_blank):
        return {"kind": d.kind, "current": d.current, "replayed": d.replayed,
                "summary": d.summary, "deleting_side": d.deleting_side}
    who = "current" if cur_blank else "replayed"
    other = "replayed" if cur_blank else "current"
    return {
        "kind": "modify_delete",
        who: "deleted",
        "summary": modify_delete_summary(who, other),
        "deleting_side": who,
    }


def compute_severity(unit: "ConflictUnit") -> str:
    """Grade a conflict's severity from cheap pre-LLM signals.

    A pure function of data already on the unit — no model, no git. Returns
    ``"low"``/``"medium"``/``"high"`` for triage/routing/attribution. The signals:

    - **Hunk size**: total non-empty lines across the three sides. Large hunks
      are harder to merge correctly.
    - **Touches a definition** (``enclosing_symbol`` set / definition-typed
      enclosing node): changes to function/class signatures are higher-stakes.
    - **Both sides changed the SAME lines** (real conflict): a genuine
      both-modified overlap is harder than a disjoint-edits case.

    "high" = large AND touches a definition, or large with a same-line
    overlap; "low" = at most 6 lines, touching no definition, with no
    same-line overlap; otherwise "medium". These are hand-sensible defaults;
    the goal is a stable pre-resolution triage signal, not a precise oracle.
    """
    # RR39-43: the hunk grain — the whole-file base for marker units
    # made _same_line_overlap structurally constant-True (every base
    # line outside the block counted as changed on both sides),
    # dead-branching severity "low" and skewing the difficulty bands.
    _cur_t, _base_t, _rep_t = _unit_side_texts(unit)
    base = _base_t.splitlines()
    cur = _cur_t.splitlines()
    rep = _rep_t.splitlines()

    # Signal 1: hunk size (total meaningful lines).
    size = sum(1 for lines in (base, cur, rep) for ln in lines if ln.strip())
    large = size >= 30

    # Signal 2: touches a definition (enclosing symbol resolved OR a definition-
    # typed enclosing node recorded by the structural enricher).
    touches_def = bool(unit.enclosing_symbol) or any(
        unit.structural_metadata.get(k)
        for k in ("enclosing_node_text", "enclosing_node_signature")
    )

    # Signal 3: both sides changed the SAME base lines (real overlap) —
    # the shared accessor, so the feature spine and this grader agree on
    # the definition. A genuine same-line conflict is harder than a
    # disjoint-edits case.
    same_line_overlap = _same_line_overlap(base, cur, rep)

    if large and touches_def:
        return "high"
    if same_line_overlap:
        return "medium" if not large else "high"
    if size <= 6 and not touches_def:
        return "low"
    return "medium"


#: The finite stand-in for "one side is empty" in ``imbalance_ratio`` —
#: larger than any real ratio (sides are line counts), so every threshold
#: consumer (``> 3.0`` rewrite-vs-edit, ``<= 2.0`` stable-token) keeps
#: inf's verdicts while serializers and statistics stay finite.
IMBALANCE_EMPTY_SIDE = 1e9


def conflict_features(unit: ConflictUnit) -> dict[str, float | int | str | bool]:
    """Flatten a conflict's characteristics into a stable feature vector.

    Surveys §6.7 (routing/hybridization) and §4.2 (balance) frame the choice of
    resolver as a function of conflict *characteristics*: size, imbalance,
    language, whether it touches a definition, whether both sides changed the
    same lines. Capybase computes these piecemeal (``compute_severity``,
    ``sbcr.balance``, the difficulty classifier) and then discards the raw
    signals — so the calibration flywheel, any future learned router, and offline
    eval have no single stable input vector.

    This pure function unifies those signals into one dict recorded on the unit
    (``structural_metadata["conflict_features"]``) and surfaced into every
    ``VerificationResult.features``, so downstream consumers read one spine
    instead of each recomputing ad-hoc signals. It reuses the exact computations
    already in ``compute_severity`` — no new heuristics.
    """
    # RR39-43: the hunk grain (the accessor's law)
    _cur_t, _base_t, _rep_t = _unit_side_texts(unit)
    base = _base_t.splitlines()
    cur = _cur_t.splitlines()
    rep = _rep_t.splitlines()

    # Hunk size: total non-empty lines across the three sides (same definition
    # as compute_severity, the documented "large" signal).
    size = sum(1 for lines in (base, cur, rep) for ln in lines if ln.strip())

    cur_n = sum(1 for ln in cur if ln.strip())
    rep_n = sum(1 for ln in rep if ln.strip())
    # One grain for both balance measures: derive balance from the same
    # counts imbalance_ratio uses (the refined triple when present).
    # sbcr.balance reads the same accessor, so the accept gate and this
    # vector answer "how imbalanced is this conflict" with one number
    # (it re-read the RAW marker sides before — a refined hunk
    # narrower than its marker block then carried two different
    # answers in one run). Same formula
    # (min/max over non-blank line counts; a 0-count side is the
    # degenerate 0.0 the SBCR gate's own definition returns).
    bal = (min(cur_n, rep_n) / max(cur_n, rep_n)
           if max(cur_n, rep_n) else 0.0)
    # imbalance_ratio: how many times larger the bigger side is (>=1.0). 1.0 =
    # balanced; large = one side dominates (the §4.2 LLM-favored regime). One
    # side empty reads IMBALANCE_EMPTY_SIDE — a finite sentinel for feature
    # hygiene (RR36-05: the comment promised the clamp the code never did;
    # raw inf reached the calibration vector, safe only by comparison luck).
    if min(cur_n, rep_n) == 0:
        imbalance = IMBALANCE_EMPTY_SIDE
    else:
        imbalance = max(cur_n, rep_n) / min(cur_n, rep_n)

    touches_def = bool(unit.enclosing_symbol) or any(
        unit.structural_metadata.get(k)
        for k in ("enclosing_node_text", "enclosing_node_signature")
    )

    # Entity-level operation counts (ConGra-style operation signatures, §3.3):
    # derived from the BASE→REPLAYED entity diff. Computed ONCE here and cached
    # on structural_metadata["entity_changes"] so every downstream consumer
    # (_commit_change_type_of, the LLM prompt's _semantic_change_block, and these
    # counts) reads from one parse instead of re-parsing 3-4× per unit. The diff
    # is None when the parser is unavailable → counts degrade to 0.
    rep_changes = _cached_entity_diff(unit, "replayed")
    cur_changes = _cached_entity_diff(unit, "current")

    return {
        "hunk_size": size,
        "current_side_lines": cur_n,
        "replayed_side_lines": rep_n,
        "balance": bal,
        "imbalance_ratio": imbalance,
        "touches_definition": bool(touches_def),
        "same_line_overlap": bool(_same_line_overlap(base, cur, rep)),
        "sibling_count": int(unit.structural_metadata.get("sibling_count", 0) or 0),
        "severity": unit.severity,
        "language": unit.language or "unknown",
        # Merge-intent classification (modify/Delete disambiguation): the conflict
        # shape from :func:`merge_intent.direction`. Read off structural_metadata
        # when already computed at extraction (avoids re-diffing); fall back to a
        # live computation so this stays a pure function of the unit.
        "merge_kind": _merge_kind_of(unit),
        "modify_delete": _merge_kind_of(unit) == "modify_delete",
        # Commit change-type: the semantic ROLE of the replayed
        # commit (test_only/config_update/feature/bugfix/refactor/unknown),
        # classified deterministically from path + the BASE→REPLAYED entity diff.
        # Grounds retry budgets (bugfix→more retries, refactor→fewer) and the LLM
        # prompt ("this is a bugfix — preserve behavior") in the commit's role.
        # Degrades to "unknown" when the structural parser is unavailable. Fed
        # the CACHED replayed diff so the BASE→REPLAYED parse happens once per
        # unit, not twice.
        "commit_change_type": _commit_change_type_of(unit, rep_changes),
        # Operation signatures (ConGra §3.3): per-entity change-type counts over
        # the BASE→REPLAYED diff. Gives the difficulty classifier and any future
        # learned router a discriminative operation view (pure-rename vs heavy
        # body-modify vs additive). 0 across the board when the parser is down.
        "ops_added": _count_change(rep_changes, "added"),
        "ops_removed": _count_change(rep_changes, "removed"),
        "ops_modified": _count_change(rep_changes, ("signature_changed", "body_changed")),
        "ops_renamed": _count_change(rep_changes, "renamed"),
        "ops_moved": _count_change(rep_changes, "moved"),
        # Value-resolution classification: when both sides preserve the SAME
        # statement shape (a return, an assignment to the same target) and only a
        # value/expression diverged, picking either side is the CORRECT merge
        # (the base operation is preserved; only the value is resolved). A
        # non-empty string ("return" / "assignment:a" / "augassign:count") gates
        # the both-sides-represented + preservation-heuristic validators so they
        # don't flag a correct one-sided merge as "dropped a side." Empty when
        # the conflict is genuine distinct additions or a shape mismatch.
        "value_resolution": _value_resolution_of(unit),
    }


def _same_line_overlap(base, cur, rep) -> bool:
    """Whether both sides changed the SAME base lines (a genuine overlap).

    Shared with ``compute_severity``'s logic: a real same-line conflict is
    harder than a disjoint-edits case. Extracted so the feature spine and the
    severity grader agree on the definition.
    """
    return bool(
        _changed_base_line_indices(base, cur) & _changed_base_line_indices(base, rep)
    )


def _changed_base_line_indices(base_lines: list[str], other_lines: list[str]) -> set[int]:
    """The set of ``base_lines`` indices that ``other_lines`` modifies.

    Shared by :func:`compute_severity` and :func:`_same_line_overlap`: a real
    same-line conflict is harder than a disjoint-edits case. Uses histogram diff
    (:mod:`capybase.diff`) to map each side's edits onto base line indices.
    """
    from capybase.diff import line_matcher

    changed: set[int] = set()
    for tag, i1, i2, _j1, _j2 in line_matcher(base_lines, other_lines).get_opcodes():
        if tag != "equal":
            changed.update(range(i1, i2))
    return changed


def _merge_kind_of(unit: ConflictUnit) -> str:
    """The merge-intent ``kind`` for ``unit`` (e.g. ``modify_delete``).

    Reads the classification off ``structural_metadata["merge_direction"]`` when
    :func:`direction` already computed it at extraction; otherwise computes it
    live so :func:`conflict_features` stays a pure function of the unit. Returns
    ``"both_modify"`` (a safe default) if anything goes wrong — the feature is
    advisory and must never crash the feature-spine computation.
    """
    cached = unit.structural_metadata.get("merge_direction")
    if isinstance(cached, dict) and cached.get("kind"):
        return str(cached["kind"])
    try:
        # RR39-34: the RR32-08 refined-side preference (the
        # _enrich_merge_direction law, through the shared accessor)
        # — the old unconditional raw triple fell back to the
        # WHOLE-FILE base for marker units whenever the cache ran
        # cold, stamping junk-direction features the resolver's own
        # classification contradicts.
        return str(_merge_direction_of(unit)["kind"])
    except Exception:  # noqa: BLE001 - advisory feature
        return "both_modify"


def _commit_change_type_of(
    unit: ConflictUnit, rep_changes: list | None = None,
) -> str:
    """The semantic ROLE of ``unit``'s replayed commit.

    Classifies the replayed commit (test_only/config_update/feature/bugfix/
    refactor/unknown) via :func:`structural.classify_commit_change` over the
    BASE→REPLAYED entity diff + the unit's path. The replayed side IS the commit
    being replayed, so its diff against base captures what the commit changed.
    Returns ``"unknown"`` on any failure (advisory; must never crash the feature
    spine). Pure function of the unit.

    ``rep_changes`` optionally supplies a pre-computed BASE→REPLAYED entity diff
    (cached by :func:`conflict_features`) so the parse is shared with the
    operation-count features. When ``None`` the diff is computed here.

    Performance guard: when the base text is >200 lines (typical for marker
    units where ``unit.base.text`` is the WHOLE file), skip — the entity diff
    is both meaningless (24K base vs 2-line side) and expensive (0.5s parse ×
    90 units = 45s). Returns "unknown" which is the correct degradation.
    """
    # Performance guard: same as _cached_entity_diff. classify_commit_change
    # would compute its own semantic_diff (parsing 24K lines) when changes=None.
    base_line_count = (unit.base.text or "").count("\n")
    if base_line_count > ENTITY_DIFF_MAX_BASE_LINES and rep_changes is None:
        return "unknown"
    try:
        from capybase.adapters import structural

        return structural.classify_commit_change(
            unit.base.text or "", unit.replayed.text or "",
            unit.path, unit.language or "",
            changes=rep_changes,
        )
    except Exception:  # noqa: BLE001 - advisory feature
        return "unknown"


# The whole-file-base cutoff for the entity diff: bases longer than this
# many lines are whole-file marker units — the diff is meaningless and the
# parse expensive. resolution_engine's entity-change block reads the same
# cutoff so it never recomputes a diff this guard deliberately cached as
# None.
ENTITY_DIFF_MAX_BASE_LINES = 200


def _cached_entity_diff(unit: ConflictUnit, side: str) -> list | None:
    """The BASE→``side`` entity diff, memoized on ``structural_metadata``.

    ``side`` is ``"current"`` or ``"replayed"``. The diff is computed once (by
    :func:`structural.semantic_diff`) and cached under
    ``structural_metadata["entity_changes"][side]`` so the feature spine, the
    commit-change-type classifier, and the LLM prompt's semantic-change block all
    share one parse per side instead of re-parsing 3-4× per unit. Returns ``None``
    when the parser is unavailable or the side fails to parse (callers degrade to
    zero-counts / "unknown").

    Performance guard: when the base text is >200 lines (typical for marker
    units where ``unit.base.text`` is the WHOLE file), the entity diff is
    both meaningless (24K base vs 2-line side = everything "deleted") and
    expensive (parsing 24K lines × 90 units = 50+ seconds). Skip it — the
    operation counts degrade to 0 and commit_change_type degrades to
    "unknown", which is the correct behavior for whole-file bases.
    """
    meta = unit.structural_metadata
    cache = meta.get("entity_changes")
    if not isinstance(cache, dict):
        cache = {}
        meta["entity_changes"] = cache
    if side in cache:
        return cache[side]
    # Performance guard: skip entity diff for large bases (whole-file marker
    # units). The semantic_diff would parse the entire file for each of 90+
    # units, adding 50+ seconds to extraction. The diff is meaningless anyway
    # (whole file vs 2-line hunk = everything deleted).
    base_line_count = (unit.base.text or "").count("\n")
    if base_line_count > ENTITY_DIFF_MAX_BASE_LINES:
        cache[side] = None
        return None
    try:
        from capybase.adapters import structural

        side_text = unit.current.text if side == "current" else unit.replayed.text
        changes = structural.semantic_diff(
            unit.base.text or "", side_text or "", unit.language or "",
        )
    except Exception:  # noqa: BLE001 - advisory
        changes = None
    # Cache even None so a repeated call doesn't re-attempt a failing parse.
    cache[side] = changes
    return changes


def _count_change(changes: list | None, types) -> int:
    """Count entity-diff entries whose ``change_type`` is in ``types``.

    ``types`` is a single change_type string or a tuple of them. Returns 0 when
    the diff is None (parser unavailable) — the operation counts degrade to zero,
    which downstream consumers (the classifier) treat as "no signal".
    """
    if not changes:
        return 0
    if isinstance(types, str):
        types = (types,)
    return sum(1 for c in changes if c.change_type in types)


def _value_resolution_of(unit: ConflictUnit) -> str:
    """The value-resolution classification of ``unit`` ("" when not applicable).

    Returns the compact feature string from
    :func:`value_resolution.classify_value_resolution` ("return" /
    "assignment:a" / "augassign:count") when both sides preserve the same
    statement shape and only a value diverged; "" otherwise (genuine distinct
    additions, shape mismatch, parse failure, unknown language).

    The base side in capybase's data model is the WHOLE base file, while the
    current/replayed sides are the marker-block interiors (hunk fragments). For
    statement-shape comparison we need the base HUNK — the region corresponding
    to the conflict — so this re-derives it via diff3 (the same source the
    refiner uses) and falls back to the whole-base text when diff3 is
    unavailable. Pure function of the unit; never raises.
    """
    try:
        from capybase.value_resolution import classify_value_resolution

        base_text = unit.base.text or ""
        # Prefer a diff3-refined base hunk if one was already recorded (tighter,
        # and matches the conflict region rather than the whole base file).
        refined = unit.structural_metadata.get("diff3_refined")
        if isinstance(refined, dict) and refined.get("base") is not None:
            base_text = refined["base"]
        else:
            # Derive the base hunk via diff3 over the three sides so the base is
            # the same shape (hunk interior) as current/replayed.
            base_hunk = _base_hunk_via_diff3(
                unit.base.text or "", unit.current.text or "",
                unit.replayed.text or "",
            )
            if base_hunk is not None:
                base_text = base_hunk
        vr = classify_value_resolution(
            base_text, unit.current.text or "", unit.replayed.text or "",
            unit.language,
        )
        return vr.as_feature() if vr else ""
    except Exception:  # noqa: BLE001 - advisory feature
        return ""


def _base_hunk_via_diff3(base: str, current: str, replayed: str) -> str | None:
    """The base region of the conflict hunk, re-derived via diff3.

    Returns the ``block.base`` of the (single) conflict block diff3 produces, or
    ``None`` when diff3 yields zero or multiple blocks (ambiguous — leave the
    caller on the whole-base text). Advisory; never raises.
    """
    try:
        from capybase.adapters.git_diff3 import merge_file_diff3
    except Exception:  # noqa: BLE001
        return None
    try:
        blocks = merge_file_diff3(base, current, replayed)
    except Exception:  # noqa: BLE001
        return None
    if blocks and len(blocks) == 1:
        return blocks[0].base
    return None


def _enclosing_symbol(worktree_text: str, block: MarkerBlock) -> str | None:
    """Best-effort enclosing symbol by Python indentation heuristics.

    A fallback signal used when the structural parser is unavailable; when
    structural context IS enabled, ``_enrich_structural`` overwrites
    ``unit.enclosing_symbol`` with the AST-resolved enclosing node. Looks
    upward for a ``def``/``class`` line whose indentation is strictly less
    than the first non-empty conflict line.
    """
    lines = worktree_text.split("\n")
    body_indent = _leading_indent(block.current_text.split("\n"))
    for ln in range(block.start - 1, -1, -1):
        line = lines[ln]
        ind = _leading_indent([line])
        if body_indent is None:
            continue
        if ind is not None and ind < body_indent:
            stripped = line.strip()
            if stripped.startswith(("def ", "class ", "async def ")):
                # the BARE name — readers match it by equality against
                # the structural units; a cut at the first space kept
                # the keyword of an async header and the colon of a
                # class header
                head = stripped.split("(", 1)[0]
                for kw in ("async def ", "def ", "class "):
                    if head.startswith(kw):
                        return head[len(kw):].rstrip(":").strip()
    return None


def _leading_indent(lines: list[str]) -> int | None:
    for line in lines:
        if not line.strip():
            continue
        return len(line) - len(line.lstrip(" "))
    return None


def _entity_name_from_signature(signature: str | None) -> str | None:
    """Bare name of the enclosing definition, to exclude it from siblings.

    Turns a signature header (``def save(self, v):`` / ``fn load(&self) -> T`` /
    ``class C:``) into just ``save`` / ``load`` / ``C`` so the sibling list
    doesn't re-show the very entity being resolved.

    Thin delegate to the shared ``structural.declaration_name`` (consolidated
    with context_builder._enclosing_name so the two cannot drift).
    """
    from capybase.adapters.structural import declaration_name
    return declaration_name(signature)


def _home_by_two_passes(units: list, candidates: list, rank_of) -> list:
    """Each unit takes the candidate that is its own, in two passes.

    ``rank_of(ui, bi)`` is the rank of candidate ``bi`` for unit ``ui``, or
    None when it is not that unit's; a lower rank is the nearer.

    The first pass walks the units with exactly one candidate of their own
    and each takes it, in the units' order. The second walks the rest, and
    each takes its nearest unused candidate.

    One greedy pass in the units' order starved a unit of its only block: a
    block that was another unit's own as well stood nearer the first unit
    and was taken there, and that other unit kept its raw sides where an
    assignment giving each its own exists. A unit with one candidate takes
    it before any other unit can. Where two units have the same single
    candidate, the one first in order keeps it, as before.

    Returns a list aligned with ``units``: a candidate, or None, per unit.
    """
    ranks = [[rank_of(ui, bi) for bi in range(len(candidates))]
             for ui in range(len(units))]
    aligned: list = [None] * len(units)
    used: set[int] = set()
    for ui, row in enumerate(ranks):
        own = [bi for bi, rank in enumerate(row) if rank is not None]
        if len(own) == 1 and own[0] not in used:
            used.add(own[0])
            aligned[ui] = candidates[own[0]]
    for ui, row in enumerate(ranks):
        if aligned[ui] is not None:
            continue
        best = None
        for bi, rank in enumerate(row):
            if rank is None or bi in used:
                continue
            if best is None or (rank, bi) < best[1:]:
                best = (bi, rank, bi)
        if best is not None:
            used.add(best[0])
            aligned[ui] = candidates[best[0]]
    return aligned


def _match_blocks_to_units(
    blocks: list, units: list, base_text: str,
) -> list:
    """Each unit takes the diff3 block that is its own.

    A block is a line range of each whole side; a unit's side is its marker
    block's. A block is the unit's conflict in two shapes. It fits the
    unit: each of its sides is one contiguous run of the unit's own and it
    can be placed in them (``_refined_placement``) — the stamp's own law,
    so nothing is matched that the stamp refuses. Or it is the unit's
    conflict through a wider window (``_is_the_unit_widened``): merge-file
    folds in a line merge-ort keeps outside the block. A block that fits is
    preferred; the tighter view is the refinement's purpose. Similarity
    says less: neighbouring conflicts one token apart are near-identical
    texts and different conflicts.

    Of the unused blocks that are the unit's, the one nearest the unit's
    own place wins: repeated conflicts are homed by order. A unit with no
    block of its own, or one whose block's base is not in the base file,
    takes None and keeps its raw sides.

    The walk is two passes (``_home_by_two_passes``). A unit with exactly
    one block of its own takes it before a neighbour standing nearer can;
    then every other unit takes its nearest unused block. One greedy pass
    in the units' order gave that block to the neighbour and left the unit
    with its raw sides, where an assignment giving each its own exists.
    Nothing is claimed twice.

    Returns a list aligned with ``units``: a block, or None, per unit.
    """
    def rank_of(ui, bi) -> "tuple[int, int] | None":
        block = blocks[bi]
        if block.base and block.base not in base_text:
            return None
        if _refined_placement(block, units[ui]) is not None:
            return (0, abs(bi - ui))
        if _is_the_unit_widened(block, units[ui]):
            return (1, abs(bi - ui))
        return None

    return _home_by_two_passes(units, blocks, rank_of)


def _match_views_to_units(blocks: list, units: list, base_text: str, view) -> list:
    """Each unit takes the block that is its own view, for the prompt.

    A view is never placed in the file, so it answers to the ownership half
    of the stamp's law alone: each of the block's sides is the unit's own
    side or one contiguous run of it, as ``view`` renders it — the
    separator projection's line space, where a statement is split at each
    separator and a conflict may open inside a line. The frames need not
    nest and a wider window is no view: both are the stamp's concern, and a
    unit without a view of its own is shown the stamp, then its raw sides.

    Of the unused views that fit, the one nearest the unit's own place wins,
    in the same two passes as the blocks' walk: a unit with exactly one
    view of its own takes it first. A block whose base is not in the base
    file, as the view renders it, fits nothing.

    Returns a list aligned with ``units``: a block, or None, per unit.
    """
    base_seen: list = []  # the base as the view renders it, when a block asks

    def rank_of(ui, bi) -> "int | None":
        block = blocks[bi]
        seen = _seen_through(units[ui], view)
        if block.base:
            if not base_seen:
                base_seen.append(view(base_text))
            if block.base not in base_seen[0]:
                return None
        if not (_is_a_run_of(block.ours, seen.current.text)
                and _is_a_run_of(block.theirs, seen.replayed.text)):
            return None
        return abs(bi - ui)

    return _home_by_two_passes(units, blocks, rank_of)


def _seen_through(unit, view):
    """The unit's sides as ``view`` renders them: what the view law reads."""
    return SimpleNamespace(
        current=ConflictSide(label=SIDE_LABEL_CURRENT_UPSTREAM,
                             text=view(unit.current.text or "")),
        replayed=ConflictSide(label=SIDE_LABEL_REPLAYED,
                              text=view(unit.replayed.text or "")),
    )


def _is_a_run_of(refined: str, side: str) -> bool:
    """A block's side is the unit's side itself, or one contiguous run of its
    lines; an empty block side is only an empty unit side — it would fit
    anywhere, and so says nothing."""
    r = newline_lines(refined or "")
    s = newline_lines(side or "")
    if r == s:
        return True
    if not r:
        return False
    n = len(r)
    return any(s[j:j + n] == r for j in range(len(s) - n + 1))


def _refined_placement(block, unit) -> dict | None:
    """The common-ground frame a refined hunk sits in, per S30-161a.

    Aligns the refined current/replayed hunks inside the worktree block's
    two marker sides. When each refined hunk occupies ONE contiguous region
    of its side, the stripped flanks are the common ground merge-file proved
    identical across the three-way — the lines a refined-width resolution
    must carry to fill the full marker_span. Merge-ort's block alignment
    can be ASYMMETRIC (one side's block copy includes the common lines, the
    other's starts below them — redis-0049's unit 7), so the wider frame
    wins; when neither frame contains the other the placement is ambiguous
    and the refinement must be declined (None).
    """

    def _frame(refined: str, side: str):
        r = newline_lines(refined)
        s = newline_lines(side)
        if r == s:
            # no stripping on this side — the empty frame (the asymmetric
            # block shape: one side's copy includes the common lines, the
            # other's is exactly the refined hunk)
            return [], []
        if not r:
            return None
        # the refined hunk must be a CONTIGUOUS SLICE of the side (a diff
        # hunk is contiguous by construction); repeated-line sides make
        # sequence alignment split spurious extra runs, so search by exact
        # slice containment — first occurrence wins
        n = len(r)
        for j in range(len(s) - n + 1):
            if s[j:j + n] == r:
                return s[:j], s[j + n:]
        return None

    cur_frame = _frame(block.ours, unit.current.text or "")
    rep_frame = _frame(block.theirs, unit.replayed.text or "")
    if cur_frame is None or rep_frame is None:
        return None

    def _contains(outer, inner) -> bool:
        import collections
        return not (collections.Counter(inner) - collections.Counter(outer))

    (cp, cs), (rp, rs) = cur_frame, rep_frame
    if _contains(cp, rp) and _contains(cs, rs):
        frame = (cp, cs)
    elif _contains(rp, cp) and _contains(rs, cs):
        frame = (rp, rs)
    else:
        return None
    return {"prefix": frame[0], "suffix": frame[1]}


def _is_the_unit_widened(block, unit) -> bool:
    """The block is this unit's conflict through a wider window.

    Merge-file folds into a conflict lines that merge-ort keeps outside the
    marker block: a closer both halves end with, a line one side changed
    cleanly. Each of the unit's sides is then one run of the block's side,
    and the lines the block holds beyond them are lines the worktree keeps
    beside the block, right above or right below it, as the current side
    wrote them or as the replayed side did. Nothing else is this unit's: a
    block from elsewhere contains its sides by an accident of repeated text
    at most, and then not beside the block.
    """
    text = getattr(unit, "original_worktree_text", "") or ""
    span = getattr(unit, "marker_span", None)
    if not text or not span:
        return False
    work = text.split("\n")
    start, end = span
    runs = []
    for side, block_side in ((unit.current.text or "", block.ours or ""),
                             (unit.replayed.text or "", block.theirs or "")):
        s, b = newline_lines(side), newline_lines(block_side)
        if not s or len(b) <= len(s):
            return False
        at = [j for j in range(len(b) - len(s) + 1) if b[j:j + len(s)] == s]
        if not at:
            return False
        runs.append((b, at, len(s)))
    (cur, cur_at, n_cur), (rep, rep_at, n_rep) = runs
    for j in cur_at:
        for k in rep_at:
            before = (cur[:j], rep[:k])
            after = (cur[j + n_cur:], rep[k + n_rep:])
            n_above, n_below = len(before[0]), len(after[0])
            if n_above != len(before[1]) or n_below != len(after[1]):
                continue
            if start - n_above < 0:
                continue
            above = work[start - n_above:start]
            below = work[end + 1:end + 1 + n_below]
            if len(below) != n_below:
                continue
            # each line beside the block is one side's or the other's
            if all(w in (c, r) for w, c, r in zip(
                    above + below, before[0] + after[0],
                    before[1] + after[1])):
                return True
    return False


def _refine_with_diff3(
    units: list[ConflictUnit],
    base_text: str,
    current_text: str,
    replayed_text: str,
    diff_algorithm: str = "histogram",
    *,
    project_separators: bool = False,
    language: str | None = None,
) -> None:
    """Refine conflict side texts with ``git merge-file --diff3``.

    Git's own 3-way merge sometimes resolves adjacent non-conflicting lines
    that the worktree markers still include. Running diff3 on the stage blobs
    gives the tightest possible conflict boundaries. When git's view of a
    conflict is smaller (fewer lines) than the worktree markers, we record the
    refined texts in ``structural_metadata["diff3_refined"]`` so the resolver
    can use them for a sharper prompt. This is advisory — the marker_span and
    original_worktree_text are unchanged (splicing still uses the worktree
    coordinates). All failures are silent no-ops.

    ``diff_algorithm`` selects the xdiff backend ( default
    histogram); passed through to :func:`merge_file_diff3`.

    ``project_separators`` (Sesame): for brace/semicolon languages,
    additionally run a projected diff3 — the three blobs with each ``{}();``
    split onto its own line — and prefer it when it produces fewer/smaller
    conflict blocks than the raw view. The recorded refined texts are the
    *projected* side fragments (advisory; splicing is unaffected). No-op for
    Python and other non-separator languages.
    """
    try:
        from capybase.adapters.git_diff3 import merge_file_diff3
    except Exception:  # noqa: BLE001
        return
    blocks = merge_file_diff3(
        base_text, current_text, replayed_text, diff_algorithm=diff_algorithm
    )
    # RR-F-18: split sub-units (#s0/#s1...) are SLICES of one parent
    # marker block; git's diff3 blocks are whole-file regions that
    # know nothing of the split. Associating them (zip by order, the
    # ±2 matcher) is split-unaware — the belts (sides_stripped,
    # placement slice-containment) make the wrong stamp unlikely, not
    # structurally impossible — and the sub-units' PRESENCE perturbs
    # the count logic for everyone (a split block forces the mismatch
    # -> alt-algorithm churn -> matcher -> bail: the whole file loses
    # refinement). Filter the sub-units out of the association: they
    # keep their raw marker sides (honest decline), and the count
    # logic runs over the unsplit remainder. FU-RR-F18 registers the
    # per-sub-unit refinement that restores their coverage.
    assoc_units = [
        u for u in units
        if "parent_unit_id" not in (u.structural_metadata or {})
    ]
    # FU-RR-F18: per-sub-unit refinement — the split sub-units filtered
    # out of the FILE-level association below keep raw marker sides ONLY
    # because that association is split-unaware. This pass runs FIRST,
    # before every file-level gate: the member refinement is independent
    # of the file association's outcome, and the three early returns
    # below (the beyond-±2 count mismatch, the matcher bail, the
    # base-substring validation) must not swallow it. But each sub-unit carries its OWN
    # sliced trio (the member split's fragments — sides at member points,
    # bases fragment-or-empty), so running diff3 on THAT trio is
    # association-by-construction: exactly ONE conflict block is the
    # member's tightened view, and the same S30-161a placement law guards
    # the stamp. Zero blocks (the member trio merges clean — there are no
    # sides to record) or more than one (diff3 split the member; a
    # sub-unit carries a single triple) keeps the honest raw decline.
    # Cost: one merge-file subprocess per sub-unit, only for split files
    # (the oversized class the member split exists for) — the coverage
    # restored for every refined-preferring consumer (the hunk-scoped
    # obligations, the union hunk bases, the resolver prompt).
    for unit in (
        u for u in units
        if "parent_unit_id" in (u.structural_metadata or {})
    ):
        try:
            sub_blocks = merge_file_diff3(
                unit.base.text or "", unit.current.text or "",
                unit.replayed.text or "",
                diff_algorithm=diff_algorithm,
            )
        except Exception:  # noqa: BLE001 — advisory; the raw sides stay
            continue
        if not sub_blocks or len(sub_blocks) != 1:
            continue
        block = sub_blocks[0]
        cur_lines = block.ours.count("\n") + 1 if block.ours else 0
        wt_lines = (unit.current.text.count("\n") + 1
                    if unit.current.text else 0)
        rep_lines = block.theirs.count("\n") + 1 if block.theirs else 0
        wt_rep_lines = (unit.replayed.text.count("\n") + 1
                        if unit.replayed.text else 0)
        sides_stripped = cur_lines < wt_lines or rep_lines < wt_rep_lines
        if sides_stripped:
            placement = _refined_placement(block, unit)
            if placement is None:
                continue
            unit.structural_metadata["diff3_refined"] = {
                "current": block.ours,
                "base": block.base,
                "replayed": block.theirs,
            }
            unit.structural_metadata["refined_placement"] = placement
        elif block.base != unit.base.text:
            unit.structural_metadata["diff3_refined"] = {
                "current": block.ours,
                "base": block.base,
                "replayed": block.theirs,
            }
    # Separator-projected pass: re-run diff3 on projected blobs
    # for brace/semicolon languages and prefer it when tighter. The projection
    # lets line-diff anchor on real statement/block boundaries.
    #
    # IMPORTANT: the projected fragments carry separator-split newlines (e.g.
    # "foo(bar)" → "foo\n(\nbar\n)") that are alignment artifacts, NOT valid
    # code. The structural resolver would splice these artifacts into the file.
    # So we store the projected blocks SEPARATELY (diff3_projected) for the LLM
    # prompt builder (which benefits from the tighter window) and keep the RAW
    # diff3 blocks as diff3_refined for the resolver and all deterministic
    # consumers.
    projected_blocks: list | None = None
    projected_is_raw = False
    if project_separators and language is not None:
        projected = _maybe_use_projected(
            blocks,
            base_text,
            current_text,
            replayed_text,
            language,
            diff_algorithm,
        )
        # Safety: if the projected merge returns [] (clean merge) but the raw
        # blocks had real conflicts, the projection silently lost them — keep
        # the raw blocks. This is critical for nlohmann-0019 where the
        # separator projection produces 0 blocks from 79 real conflicts.
        # ``not blocks``: merge-file may have failed and answered None.
        if projected is not None and (len(projected) > 0 or not blocks):
            # Only use projected for diff3_projected (prompt builder). Keep raw
            # blocks for diff3_refined (resolver). When the projected block
            # count matches the unit count, store it for the prompt builder.
            if len(projected) == len(assoc_units):
                projected_blocks = projected
                # the projection bought nothing here: these are the raw blocks
                projected_is_raw = projected is blocks
    if not blocks or len(blocks) != len(assoc_units):
        # Multi-diff portfolio: try alternative diff algorithms before giving
        # up. Different algorithms (patience, minimal, myers) produce different
        # block alignments; patience in particular avoids poor alignments caused
        # by unimportant matching lines (braces from different functions). This
        # is the fix for cases where histogram fails to align blocks, leaving
        # _prompt_sides with the whole-file base (the root cause of OVERSIZED).
        for alt_algo in ("patience", "minimal", "myers"):
            if alt_algo == diff_algorithm:
                continue
            try:
                alt_blocks = merge_file_diff3(
                    base_text, current_text, replayed_text,
                    diff_algorithm=alt_algo,
                )
            except Exception:  # noqa: BLE001
                continue
            if alt_blocks and len(alt_blocks) == len(assoc_units):
                blocks = alt_blocks
                break
    if not blocks or not (len(assoc_units) - 2
                          <= len(blocks) <= len(assoc_units) + 2):
        # too far from the marker parser's count to be the same conflicts
        return
    # Every unit is homed by the placement law, whatever the counts: the
    # block it takes is one whose sides are runs of its own. A count that
    # happens to match says nothing — merge-ort and merge-file can list the
    # same number of conflicts over different lines, and stamping by
    # position then gave a unit its neighbour's sides.
    aligned = _match_blocks_to_units(blocks, assoc_units, base_text)
    for unit, block in zip(assoc_units, aligned):
        if block is None:
            # no block of its own: the raw marker sides are the truth
            continue
        # Only record if diff3 produced a tighter view (shorter sides).
        cur_lines = block.ours.count("\n") + 1 if block.ours else 0
        wt_lines = unit.current.text.count("\n") + 1 if unit.current.text else 0
        rep_lines = block.theirs.count("\n") + 1 if block.theirs else 0
        wt_rep_lines = (unit.replayed.text.count("\n") + 1
                        if unit.replayed.text else 0)
        sides_stripped = cur_lines < wt_lines or rep_lines < wt_rep_lines
        if sides_stripped:
            # S30-161a: a NARROWER refined hunk must carry its placement
            # within the worktree marker block. The lines the refinement
            # stripped are common ground (merge-file proved them identical
            # across the three-way); a refined-width resolution spliced
            # into the full marker_span drops them (redis-0049: the
            # loop-header trio before one block and the decrRefCount pair
            # beside another — the assembly's out-of-span-looking line
            # loss). No single contiguous placement → the refinement is
            # unsafe for this unit; keep the raw marker sides instead.
            placement = _refined_placement(block, unit)
            if placement is None:
                continue
            unit.structural_metadata["diff3_refined"] = {
                "current": block.ours,
                "base": block.base,
                "replayed": block.theirs,
            }
            unit.structural_metadata["refined_placement"] = placement
        elif block.base != unit.base.text:
            unit.structural_metadata["diff3_refined"] = {
                "current": block.ours,
                "base": block.base,
                "replayed": block.theirs,
            }
    # Store projected blocks SEPARATELY for the LLM prompt builder. These carry
    # separator-split newlines (alignment artifacts) so they MUST NOT be used by
    # the structural resolver or any consumer whose output is spliced into the
    # file. The prompt builder (_prompt_sides) prefers these when available for
    # a tighter conflict window.
    #
    # The window is homed like the stamp above it: through a block that is
    # the unit's own, never by position. Zipped by place, a file whose
    # conflicts merge-file lists over other lines than merge-ort's showed the
    # model a look-alike's sides (one block, one unit, the block an
    # overload's fourteen lines below the unit's), and its answer to that
    # conflict was spliced into this one. The blocks are the raw ones — the
    # stamp's own association — or separator-split views, each fitted to the
    # unit as the projection renders it. A unit with no view of its own is
    # left unstamped: the prompt falls back to the stamp, then to the raw
    # marker sides.
    if projected_blocks is not None:
        if projected_is_raw:
            # the stamp's own association, when these are the blocks it homed
            shown = (aligned if projected_blocks is blocks
                     else _match_blocks_to_units(
                         projected_blocks, assoc_units, base_text))
        else:
            from capybase.adapters.separator_projection import project_separators
            shown = _match_views_to_units(
                projected_blocks, assoc_units, base_text,
                lambda text: project_separators(text, language))
        for unit, pblock in zip(assoc_units, shown):
            if pblock is None:
                continue
            unit.structural_metadata["diff3_projected"] = {
                "current": pblock.ours,
                "base": pblock.base,
                "replayed": pblock.theirs,
            }


def _maybe_use_projected(
    raw_blocks: list | None,
    base_text: str,
    current_text: str,
    replayed_text: str,
    language: str,
    diff_algorithm: str,
) -> list | None:
    """Run a separator-projected diff3; prefer it when it's tighter.

    Returns the projected blocks if they have fewer conflict regions or a smaller
    total side-line footprint than ``raw_blocks``; otherwise returns the raw
    blocks unchanged. The projected side texts are the separator-split fragments
    — they carry the same content, just aligned on statement/block boundaries, so
    the resolver/prompt see a tighter conflict window. A no-op (returns raw) when
    the language isn't a separator language or the projected merge fails.
    """
    try:
        from capybase.adapters.git_diff3 import merge_file_diff3
        from capybase.adapters.separator_projection import project_separators, supports
    except Exception:  # noqa: BLE001
        return raw_blocks
    if not supports(language):
        return raw_blocks
    pb, pc, pr = (
        project_separators(base_text, language),
        project_separators(current_text, language),
        project_separators(replayed_text, language),
    )
    # If projection changed nothing (no separators present), skip the extra call.
    if pb == base_text and pc == current_text and pr == replayed_text:
        return raw_blocks
    projected = merge_file_diff3(pb, pc, pr, diff_algorithm=diff_algorithm)
    if projected is None:
        return raw_blocks  # projected merge itself failed → keep the raw view
    # A clean projected merge ([]) is the strongest improvement: the projected
    # alignment recognized the sides as compatible where raw diff3 saw a
    # conflict. Always prefer it.
    if len(projected) == 0:
        return projected
    raw_cost = _blocks_cost(raw_blocks)
    proj_cost = _blocks_cost(projected)
    # Prefer the projected view when it has strictly fewer regions or a strictly
    # smaller total footprint. Ties go to the raw view (no benefit to switching).
    if len(projected) < len(raw_blocks or []) or (
        len(projected) == len(raw_blocks or []) and proj_cost < raw_cost
    ):
        return projected
    return raw_blocks


def _blocks_cost(blocks: list | None) -> int:
    """Total side-line footprint of a set of diff3 blocks (ours+theirs lines).

    A cheaper proxy for "how much conflict text the model sees" — fewer/smaller
    is better. Returns a large sentinel for None so the comparison in
    :func:`_maybe_use_projected` never prefers an absent raw view.
    """
    if not blocks:
        return 1 << 30
    return sum(
        (b.ours.count("\n") + 1 if b.ours else 0)
        + (b.theirs.count("\n") + 1 if b.theirs else 0)
        for b in blocks
    )


def _blank_markers(text: str, language: str | None = None) -> str:
    """Replace conflict-marker blocks with comments so the parser can parse.

    Thin delegate to the canonical ``verification._blank_markers`` (language-
    aware: uses ``//`` for Rust, ``#`` otherwise, and comments out the second
    side's body to avoid duplicate-definition false errors in multi-hunk
    files). The prior local copy was a stale bug: it always used ``#`` and left
    both sides as live code, causing false-positive syntax rejections.
    Imported lazily to avoid a top-level import cycle
    (verification → conflict_extractor is lazy already).
    """
    from capybase.verification import _blank_markers as _canonical
    return _canonical(text, language)


def _enrich_structural(
    units: list[ConflictUnit],
    worktree_text: str,
    base_text: str,
    cfg: "StructuralConfig",
) -> None:
    """Populate ``structural_metadata`` with abstract-parser structural data per unit.

    Lazy-imports the structural adapter so capybase works without the
    ``structural`` extra. For each unit whose language has an available grammar
    we resolve the lowest enclosing node and a base fingerprint. RR39-35: the
    enclosing node AND its siblings resolve against the MARKER-BLANKED
    WORKTREE (``_wt_blanked`` — same line grid as the spans the unit
    carries; the base blob's grid diverges by every earlier marker
    block's width), while the fingerprint half stays on BASE so it
    reflects real structure outside the conflict.

    For the AstPreservationValidator, the base fingerprint is of nodes OUTSIDE
    the conflict span — so after splicing a candidate into the worktree and
    re-fingerprinting, unchanged nodes match. All failures are silent no-ops.
    """
    try:
        from capybase.adapters import structural
    except Exception:  # noqa: BLE001
        return
    # RR39-35: the blanked worktree is grid-identical to the worktree
    # marker_span indexes (markers comment out line-for-line) and
    # parseable by construction. RR40-19: blanked in the UNIT'S
    # language (memoized per language) — the language=None '#'
    # blanking was harmless to tree-sitter's recovery but its lines
    # rode enclosing_node_text into the prompts ('# conflict-marker'
    # is attribute syntax in Rust, a stray directive in C).
    _wt_blanked_by_lang: dict[str, str] = {}
    for unit in units:
        lang = unit.language
        if lang is None or lang not in cfg.languages:
            continue
        if not structural.is_available(lang):
            continue
        if unit.marker_span is None:
            continue
        _wt_blanked = _wt_blanked_by_lang.get(lang)
        if _wt_blanked is None:
            _wt_blanked = _wt_blanked_by_lang[lang] = _blank_markers(
                worktree_text, lang)
        # RR39-35: the enclosing-node grid — marker_span indexes the
        # WORKTREE, and base_text diverges from it by the accumulated
        # width of every earlier marker block, so every unit after the
        # first resolved the WRONG enclosing entity (the docstring's
        # "same line layout outside the conflict" premise holds only
        # for the first block). Resolve on the MARKER-BLANKED
        # worktree: line-for-line identical to the grid marker_span
        # indexes, and structurally clean (the unit's own comment
        # syntax — the fingerprint half's substrate, RR40-19).
        node = structural.enclosing_node(
            _wt_blanked, unit.marker_span, lang)
        if node is not None:
            lines = node.span[1] - node.span[0] + 1
            # If the enclosing node is huge, the whole-module text is not a
            # useful "isolated block" — keep the line window instead.
            if lines <= cfg.max_enclosing_node_lines:
                unit.structural_metadata["enclosing_node_type"] = node.node_type
                unit.structural_metadata["enclosing_node_span"] = list(node.span)
                unit.structural_metadata["enclosing_node_text"] = node.text
                if node.signature:
                    unit.structural_metadata["enclosing_node_signature"] = node.signature
                    # AST signature is sharper than the indent heuristic.
                    unit.enclosing_symbol = node.signature
                unit.unit_kind = "ast_region"
                # Sibling entities (Rover): the OTHER methods/
                # fields co-located in the same container as this conflict. The
                # model sees the entity neighborhood it must stay consistent with
                # (shared conventions, callers/callees in-file) — prior work's
                # finding that *some* structured context lifts LLM output, at
                # near-zero cost. Enumerated from BASE (the clean, parseable
                # blob), excluding the enclosing entity itself. Advisory.
                try:
                    own_name = _entity_name_from_signature(node.signature)
                    # RR39-35: node.span rides the BLANKED-WORKTREE
                    # grid now — the sibling enumeration reads the
                    # same grid (base_text's layout diverges past the
                    # first marker block).
                    siblings = structural.sibling_signatures(
                        _wt_blanked, lang, node.span, exclude=own_name
                    )
                    if siblings:
                        unit.structural_metadata["sibling_entities"] = siblings
                except Exception:  # noqa: BLE001 - siblings are advisory
                    pass
        # Base fingerprint of the file's structure OUTSIDE the conflict span.
        # Computed on the marker-blanked WORKTREE (not the clean BASE): the
        # worktree has the same non-conflict code as BASE, but with conflict
        # markers at each block. Blanking those markers to comments gives a
        # structural skeleton that the spliced result (with sibling markers
        # also blanked) should match. Using BASE directly would never match
        # because BASE has no markers at all, so its node structure differs
        # from the marker-blanked worktree at every conflict position.
        blanked_worktree = _wt_blanked
        fp_outside, _ = structural.fingerprint_region(
            blanked_worktree, lang, unit.marker_span
        )
        if fp_outside is not None:
            unit.structural_metadata["ast_fingerprint_base_outside"] = fp_outside
