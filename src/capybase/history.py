"""History-awareness substrate — read-only data layer for rebase context.

This module gives capybase the first real answer to "where is this conflict in
the commit sequence, what later commits touch the same region, what did the
final branch intend, and have we seen this shape before?" It is deliberately a
*data* layer, not a resolver: history is injected as context, diagnostics, and
(one narrow) future-compatibility probe, never as an override of local
side-obligation validation.

DESIGN CONTRACT (phase-one non-goals + invariants)
--------------------------------------------------

Non-goals (explicitly deferred):
- Jujutsu-style first-class conflicted commits. Vanilla Git only.
- Continuing rebases through unresolved conflicts.
- A generic ``ResolutionMechanism`` interface. The existing ordered pipeline
  (structural → combination → block-capture → LLM → manual) stays; history is
  added as data/context/diagnostics, not a pipeline rewrite.
- Auto-applying old resolutions (``rerere++`` apply). The experience store gains
  history-aware *retrieval* first; trust-scored reuse is a later phase.

Invariants (must always hold):
- **Read-only until validated.** History features never mutate the repo or the
  rebase; they only inform the prompt, the features dict, and (later) an
  advisory future-apply probe in a throwaway worktree.
- **Never overrides local validation.** A history hint never overrides a failed
  side-obligation / syntax / splice check. History can *add* a reason to
  escalate, never a reason to accept something invalid.
- **Degrades to current behavior.** When the structural parser, the rebase-merge state,
  or the commit sequence is unavailable, every history function returns empty/
  None and the pipeline behaves exactly as it does today.
- **Vanilla-Git compatible.** No reliance on non-standard git features; the
  commit sequence comes from ``git rev-list``, the current replay position from
  ``.git/rebase-merge/stopped-sha``.

The types below are journal-serializable (plain dataclasses / pydantic models)
so a session's history context can be replayed in tests.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import re


# ---------------------------------------------------------------------------
# Step 2: RebasePlan + ReplayCommit — the source commit sequence
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ReplayCommit:
    """One commit in the source sequence being replayed onto the target.

    ``index`` is 0-based into the replay order (oldest first). ``touched_files``
    is the set of paths the commit changed (repo-relative). ``patch_id`` is a
    stable content hash of the commit's diff (``git patch-id``) for matching
    across rebases; empty when unavailable.
    """

    oid: str
    parent_oid: str
    subject: str
    body_summary: str
    touched_files: list[str]
    diffstat: dict[str, int]
    patch_id: str
    index: int  # 0-based position in the replay order

    def to_dict(self) -> dict[str, Any]:
        return {
            "oid": self.oid, "parent_oid": self.parent_oid,
            "subject": self.subject, "body_summary": self.body_summary,
            "touched_files": list(self.touched_files), "diffstat": dict(self.diffstat),
            "patch_id": self.patch_id, "index": self.index,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ReplayCommit":
        # Re-enforce the subject/body caps on load too (not just at parse time),
        # so a corrupted/hand-edited rebase_plan.json with an oversized subject
        # is truncated before it reaches history features (#idea 3 robustness).
        from capybase.git_backend import _MAX_BODY_LEN, _MAX_SUBJECT_LEN, _cap_text

        return cls(
            oid=str(d.get("oid", "")), parent_oid=str(d.get("parent_oid", "")),
            subject=_cap_text(str(d.get("subject", "")), _MAX_SUBJECT_LEN),
            body_summary=_cap_text(str(d.get("body_summary", "")), _MAX_BODY_LEN),
            touched_files=list(d.get("touched_files") or []),  # RR39-61: explicit null
            diffstat=dict(d.get("diffstat") or {}),  # RR39-61
            patch_id=str(d.get("patch_id", "")),
            # RR28-27: a hand-edited rebase_plan.json must
            # degrade, not kill ingestion — _safe_int is the
            # same function's tolerance helper
            index=_safe_int(d.get("index", 0)) or 0,
        )


@dataclass(frozen=True)
class RebasePlan:
    """The full source-sequence + target picture, captured once at rebase start.

    Generated for both real and dry-run rebases and written to the session
    directory (``rebase_plan.json``) so the orchestrator, validators, and tests
    can replay the same history. This directly addresses vanilla rebase's core
    limitation: it resolves each replayed commit locally, without global
    knowledge of the source sequence or the target history.
    """

    source_commits: list[ReplayCommit]  # oldest-first replay order
    target_base_oid: str  # merge-base of source-tip and target
    target_tip_oid: str  # the onto/upstream tip
    source_tip_oid: str  # the pre-rebase HEAD (branch tip being replayed)
    created_at: str  # ISO-8601 timestamp

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_commits": [c.to_dict() for c in self.source_commits],
            "target_base_oid": self.target_base_oid,
            "target_tip_oid": self.target_tip_oid,
            "source_tip_oid": self.source_tip_oid,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "RebasePlan":
        return cls(
            source_commits=[ReplayCommit.from_dict(c)
                          for c in (d.get("source_commits") or [])],  # RR39-61
            target_base_oid=str(d.get("target_base_oid", "")),
            target_tip_oid=str(d.get("target_tip_oid", "")),
            source_tip_oid=str(d.get("source_tip_oid", "")),
            created_at=str(d.get("created_at", "")),
        )

    def commit_by_oid(self, oid: str) -> ReplayCommit | None:
        """The replay commit with this OID, or None."""
        for c in self.source_commits:
            if c.oid == oid:
                return c
        return None

    def index_of(self, oid: str) -> int | None:
        """The 0-based replay index of ``oid``, or None."""
        c = self.commit_by_oid(oid)
        return c.index if c is not None else None


# ---------------------------------------------------------------------------
# Step 4: RegionKey — the lightweight structural coordinate
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RegionKey:
    """A lightweight structural coordinate for a conflict region.

    Built from the structural metadata capybase already computes at extraction
    (enclosing node type/signature/span + AST fingerprint) — no recomputation.
    This is the "light abstract parsing" coordinate system: it distinguishes
    functions, classes, impls, import blocks, config sections, etc., WITHOUT
    parsing expression internals. Used to identify later commits touching the
    same region, key reuse matches, and scope diagnostics — avoiding fragile
    dependence on line numbers alone.

    ``structural_hash`` is the AST-fingerprint of the file's structure OUTSIDE
    the conflict span (already computed by ``fingerprint_region`` at extraction);
    it's stable under whitespace/formatting changes. When the parser is
    unavailable, ``kind`` falls back to ``"unknown"`` and only path+span carry
    identity (the current behavior).
    """

    path: str
    language: str | None
    kind: str  # function | class | impl | import_block | config_block | text_block | unknown
    name: str | None  # the enclosing symbol/signature (e.g. "ConfigLoader.parse")
    enclosing_node_type: str | None
    start_line: int | None
    end_line: int | None
    structural_hash: str  # the outside-fingerprint; "" when unavailable

    def display(self) -> str:
        """A compact ``path :: kind > name`` coordinate for reports/bundles."""
        parts = [self.path]
        if self.kind and self.kind != "unknown":
            parts.append(self.kind)
        if self.name:
            parts.append(self.name)
        return " :: ".join(parts[:1]) + ((" > " + " > ".join(parts[1:])) if len(parts) > 1 else "")


def _safe_int(value: Any) -> int | None:
    """Parse an int defensively — None on TypeError/ValueError."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def region_key_from_unit(unit: Any) -> RegionKey:
    """Build a :class:`RegionKey` from a ConflictUnit's existing metadata.

    Pure: assembles data already stamped onto ``unit.structural_metadata`` at
    extraction (enclosing_node_type/signature/span, ast_fingerprint_base_outside)
    plus the unit's path/language/marker_span. Degrades to an ``unknown``-kind
    key (path + span only) when the structural layer didn't run — matching the
    current behavior for un-enriched units.
    """
    meta = getattr(unit, "structural_metadata", {}) or {}
    node_type = meta.get("enclosing_node_type")
    signature = meta.get("enclosing_node_signature") or getattr(unit, "enclosing_symbol", None)
    span = meta.get("enclosing_node_span")
    fingerprint = meta.get("ast_fingerprint_base_outside") or ""
    marker_span = getattr(unit, "marker_span", None)

    # Derive a coarse kind from the node type / signature (no expression parsing).
    kind = _coarse_kind(node_type, signature)

    # Span: prefer the enclosing-node span (the whole logical block); fall back
    # to the marker span (the conflict region itself). Use _safe_int to handle
    # malformed/corrupted metadata without crashing.
    start_line = end_line = None
    if isinstance(span, (list, tuple)) and len(span) == 2:
        start_line, end_line = _safe_int(span[0]), _safe_int(span[1])
    elif isinstance(marker_span, (list, tuple)) and len(marker_span) == 2:
        start_line, end_line = _safe_int(marker_span[0]), _safe_int(marker_span[1])

    return RegionKey(
        path=getattr(unit, "path", ""),
        language=getattr(unit, "language", None),
        kind=kind,
        name=signature,
        enclosing_node_type=node_type,
        start_line=start_line,
        end_line=end_line,
        structural_hash=fingerprint,
    )


_NODE_KIND_MAP = {
    # The abstract parser emits coarse kinds (function/class/method/field/
    # module_stmt/unknown_block) as NodeInfo.node_type, which the conflict
    # extractor stamps into ``enclosing_node_type``. These map directly.
    "function": "function",
    "method": "method",
    "class": "class",
    "field": "field",
    "module_stmt": "module_stmt",
    # Legacy tree-sitter node types — kept for backward compatibility with
    # metadata persisted before the parser migration (e.g. an Experience store
    # or journal from an older capybase run). Production no longer produces
    # these, but recognizing them keeps historical region-key matching intact.
    "function_definition": "function",
    "function_item": "function",
    "class_definition": "class",
    "struct_item": "class",
    "impl_item": "impl",
    "implementation_list": "impl",
    "enum_item": "class",
    "trait_item": "class",
    "decorated_definition": "function",
}


def _coarse_kind(node_type: str | None, signature: str | None) -> str:
    """Map a parsed node type / signature to a coarse RegionKey kind.

    ``node_type`` is the abstract parser's coarse kind (``function``/``class``/
    ``method``/...) when structural enrichment ran; trust it directly. When the
    node_type is absent or ``unknown_block`` (the parser couldn't classify it),
    fall back to inferring the kind from the declaration signature — the prefix
    of the ``def``/``fn``/``class``/``struct``/``impl`` header line.
    """
    if node_type and node_type in _NODE_KIND_MAP:
        return _NODE_KIND_MAP[node_type]
    if signature:
        sig = signature.strip()
        if sig.startswith(("def ", "async def ")):
            return "function"
        if sig.startswith("class "):
            return "class"
        if sig.startswith((
                "fn ", "pub fn ", "async fn ", "pub async fn ")):
            return "function"
        if sig.startswith((
                "struct ", "pub struct ", "enum ", "pub enum ",
                "trait ", "pub trait ")):
            return "class"
        if sig.startswith("impl "):
            return "impl"
    return "unknown"


# ---------------------------------------------------------------------------
# Step 5: HistoryContext + HistoryQueryService (the query layer)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class HistoryContext:
    """The history facts relevant to one conflict, answered by the query service.

    Every field degrades to an empty list / None when the data is unavailable,
    so a resolver/validator that reads it stays correct without history. This is
    the payload that flows into prompt context (step 7), advisory features
    (step 8), and (later) the future-apply probe (step 9).
    """

    current_replay_commit: ReplayCommit | None
    source_commit_index: int | None  # 0-based position; None when unknown
    source_commit_count: int  # total replayed commits
    previous_source_commits_touching_file: list[ReplayCommit]
    future_source_commits_touching_file: list[ReplayCommit]
    future_source_commits_touching_region: list[ReplayCommit]
    recent_target_commits_touching_file: list[ReplayCommit]
    # How the future-region matches were established (#9 step 1, history
    # confidence). ``"diff"`` = diff-overlap (high trust); ``"heuristic"`` =
    # subject-name fallback (low trust); ``"none"`` = no region matches or no
    # region detection ran. The strongest method that yielded a match wins.
    region_detection_method: str = "none"

    @property
    def has_future_touches(self) -> bool:
        """Whether any later source commit touches the same file (lookahead relevance)."""
        return bool(self.future_source_commits_touching_file)

    @property
    def has_future_region_touches(self) -> bool:
        """Whether any later source commit touches the same REGION (stronger)."""
        return bool(self.future_source_commits_touching_region)

    def to_features(self) -> dict[str, float | int | str | bool]:
        """A compact feature dict for the risk/calibration spine (step 8)."""
        return {
            "history_source_commit_index": self.source_commit_index if self.source_commit_index is not None else -1,
            "history_source_commit_count": self.source_commit_count,
            "history_future_file_touch_count": len(self.future_source_commits_touching_file),
            "history_future_region_touch_count": len(self.future_source_commits_touching_region),
            "history_target_recent_file_touch_count": len(self.recent_target_commits_touching_file),
            "history_has_context": self.current_replay_commit is not None,
            "history_region_detection_method": self.region_detection_method,
        }


def _region_name(name: str) -> str:
    """The symbol a region's name carries: what stands before its parameter
    list and its generic arguments, the last whitespace-delimited token of
    that — a dotted name keeps its whole path (``ConfigLoader.parse``,
    ``ns::Foo::bar``; the separators are not cut), so both readers build
    their needle from the full dotted spelling — without the trailing
    punctuation of a declaration. Two seats read a region's name in a
    commit's text — its subject and its diff — and each wrote the three
    steps out."""
    name = (name or "").split("(")[0].split("<")[0].strip()
    name = name.split()[-1] if name else ""
    return name.rstrip(":=(<")


class HistoryQueryService:
    """Answers narrow history questions from a :class:`RebasePlan`.

    Constructed once with the plan (and optional recent-target commits); called
    per conflict via :meth:`for_conflict`. Read-only: never touches the repo.
    When the plan is empty (no rebase, or history unavailable), every query
    returns an empty :class:`HistoryContext` — the pipeline degrades to current
    behavior.
    """

    def __init__(
        self,
        plan: RebasePlan | None = None,
        *,
        recent_target_commits: list[ReplayCommit] | None = None,
        git: "object | None" = None,
    ) -> None:
        self._plan = plan
        self._recent_target = recent_target_commits or []
        # An optional GitBackend for diff-based region matching (step 2). When
        # set, _touches_region can parse the future commit's patch hunks against
        # the RegionKey span. When None, falls back to the subject heuristic.
        self._git = git

    @classmethod
    def empty(cls) -> "HistoryQueryService":
        """A service with no plan — all queries yield empty context."""
        return cls(plan=None)

    def for_conflict(
        self,
        unit: Any,
        *,
        replayed_commit_oid: str | None = None,
        region_key: RegionKey | None = None,
    ) -> HistoryContext:
        """The history context for one conflict.

        ``replayed_commit_oid`` is the commit currently being replayed (from
        ``.git/rebase-merge/stopped-sha``); None when unknown. ``region_key`` is
        the structural coordinate (from :func:`region_key_from_unit`); when
        omitted it's computed from the unit. Returns an empty context when no
        plan is set.
        """
        if self._plan is None or not self._plan.source_commits:
            return self._empty_context()
        if region_key is None:
            region_key = region_key_from_unit(unit)
        path = getattr(unit, "path", "") or region_key.path

        commits = self._plan.source_commits
        current = None
        idx = None
        if replayed_commit_oid:
            current = self._plan.commit_by_oid(replayed_commit_oid)
            idx = self._plan.index_of(replayed_commit_oid)

        # If we don't know the current commit, we can't slice future/past.
        if idx is None:
            return HistoryContext(
                current_replay_commit=None, source_commit_index=None,
                source_commit_count=len(commits),
                previous_source_commits_touching_file=[],
                future_source_commits_touching_file=[],
                future_source_commits_touching_region=[],
                recent_target_commits_touching_file=[
                    c for c in self._recent_target if path and path in c.touched_files
                ],
            )

        previous_file = [c for c in commits[:idx] if path and path in c.touched_files]
        future_file = [c for c in commits[idx + 1:] if path and path in c.touched_files]
        # _touches_region returns (touches, method); we keep the strongest method
        # that yielded a match so history confidence (#9 step 1) can weight diff
        # matches above subject-heuristic matches.
        future_region: list[ReplayCommit] = []
        # RR28-24: diff_symbol — the RR18-10 symbol-scan rescue — is the
        # STRONGEST method (the changed code itself names the region,
        # tighter than span overlap, never mind the subject heuristic);
        # rank 0 let it lose to "none" while region matches existed.
        method_rank = {"diff_symbol": 3, "diff": 2, "heuristic": 1,
                       "none": 0}
        best_method = "none"
        for c in future_file:
            touches, method = self._touches_region(c, region_key)
            if touches:
                future_region.append(c)
                if method_rank.get(method, 0) > method_rank.get(best_method, 0):
                    best_method = method
        return HistoryContext(
            current_replay_commit=current,
            source_commit_index=idx,
            source_commit_count=len(commits),
            previous_source_commits_touching_file=previous_file,
            future_source_commits_touching_file=future_file,
            future_source_commits_touching_region=future_region,
            recent_target_commits_touching_file=[
                c for c in self._recent_target if path and path in c.touched_files
            ],
            region_detection_method=best_method if future_region else "none",
        )

    def _touches_region(
        self, commit: ReplayCommit, key: RegionKey
    ) -> tuple[bool, str]:
        """Whether a future commit touches the same region, and by what method.

        Two strategies, diff-based first (step 2), subject heuristic as fallback:

        1. **Diff-based** (when ``self._git`` is set + the region has a span):
           get the future commit's patch for ``key.path``, parse its ``@@`` hunks
           into parent-version line ranges, and check whether any range overlaps
           ``key.start_line..end_line`` (the enclosing node span). This catches
           commits that edit the same function WITHOUT naming it in the message.

        2. **Subject heuristic** (fallback): the commit subject/body mentions the
           region name. Low recall but safe; used when git is unavailable or the
           span is unknown.

        Returns ``(touches, method)`` where ``method`` is ``"diff"``,
        ``"heuristic"``, or ``"none"`` (no detection ran / no match). The method
        feeds the history-confidence score (#9 step 1): a diff match is far more
        trustworthy than a subject-string guess.
        """
        # Strategy 1: diff-based line-range overlap.
        if self._git is not None and key.start_line is not None and key.end_line is not None:
            diff_result = self._diff_touches_span(commit, key)
            if diff_result is True:
                return True, "diff"
            if diff_result is False:
                # RR18-10: a no-overlap verdict is only sound in the
                # SAME coordinate frame — key.start/end_line come
                # from the conflicted worktree/base-blob AST while
                # the hunks are in the future commit's PARENT's
                # space, and earlier replayed/upstream commits can
                # shift lines arbitrarily between them. Before
                # conceding, scan the commit's CHANGED LINES for the
                # region's symbol — far tighter than the noisy
                # subject heuristic (the changed code itself names
                # the region), and the miss cost is asymmetric: a
                # false negative skips the future-apply probe and
                # accepts a resolution that breaks a later replay
                # step, the exact failure this layer exists to
                # prevent; a false positive costs one probe.
                if key.name and self._diff_touches_symbol(commit, key):
                    return True, "diff_symbol"
                # Diff fetched OK and showed NO overlap and no symbol
                # mention — trust it; do NOT fall through to the
                # noisy subject heuristic.
                return False, "diff"
            # diff_result is None → fetch failed → fall through to subject heuristic.
        # Strategy 2: subject-name fallback. RR33-08: guard the
        # POST-transform value (the _diff_touches_symbol twin's
        # form) — a truthy raw name like "<anonymous>" transforms to
        # an empty list and the pre-transform guard raised IndexError
        # out of the degrade-to-empty contract.
        if key.kind == "unknown" or not key.name:
            return False, "none"
        name = _region_name(key.name)
        if not name:
            return False, "none"
        haystack = f"{commit.subject} {commit.body_summary}".lower()
        # RR57-91: \b-bounded — the old substring test matched region
        # "map" inside "hashmap" (recall without the boundary is a
        # false-touch).
        return (bool(re.search(
            r"\b" + re.escape(name.lower()) + r"\b", haystack)),
            "heuristic")

    def _diff_touches_span(self, commit: ReplayCommit, key: RegionKey) -> bool | None:
        """Whether the future commit's diff for ``key.path`` overlaps the span.

        Fetches ``git diff parent..child -- <path>``, parses the ``@@ ...`` hunk
        headers to extract parent-version line ranges, and checks overlap against
        ``key.start_line..key.end_line`` (0-based, inclusive — the capybase span
        convention). Git diff hunks are 1-based, so we convert:
        ``hunk_lo = start - 1; hunk_hi = hunk_lo + max(count - 1, 0)``
        (the inclusive end of a 0-based span of ``count`` lines).

        Returns:
        - ``True`` if any hunk overlaps the region span.
        - ``False`` if the diff was fetched OK but NO hunk overlaps.
        - ``None`` if the diff couldn't be fetched (fetch failed, git unavailable,
          or empty patch) — the caller falls through to the subject heuristic.
        """
        if self._git is None:
            return None
        try:
            patch = self._git._run_raw(  # noqa: SLF001
                ["diff", "--no-color", "--unified=0",
                 f"{commit.parent_oid}..{commit.oid}", "--", key.path]
            ).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - advisory
            return None
        if not patch or not patch.strip():
            return None  # empty diff — can't tell (could be binary or fetch issue)
        region_lo, region_hi = key.start_line, key.end_line
        # RR39-62: an unresolvable RegionKey (line numbers never
        # extracted) declines — the comparison below raised
        # TypeError between int and None.
        if region_lo is None or region_hi is None:
            return None
        found_any_hunk = False
        for m in re.finditer(r"^@@ -(\d+)(?:,(\d+))? \+", patch, re.MULTILINE):
            found_any_hunk = True
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) else 1
            # Convert 1-based git diff to 0-based capybase span convention.
            hunk_lo = start - 1
            hunk_hi = hunk_lo + max(count - 1, 0)
            # For insert-only hunks (count=0 in git, meaning pure insertion),
            # the insertion point is AT `start - 1`. Check if it's inside the region.
            if count == 0:
                # RR18-10: a top-of-file pure insertion is
                # @@ -0,0 +1,N @@ — start 0 made hunk_lo -1 and
                # region_lo <= -1 never held, so insertions before
                # line 1 were unmatchable; the insertion point clamps
                # to 0-based 0.
                ins_point = max(start - 1, 0)
                if region_lo <= ins_point <= region_hi:
                    return True
                continue
            # Normal hunk: overlap check.
            if hunk_lo <= region_hi and hunk_hi >= region_lo:
                return True
        # If we found hunks but none overlapped, that's a definitive "no".
        # If we found no hunks at all (parse failure), return None (unknown).
        return False if found_any_hunk else None

    def _diff_touches_symbol(self, commit: "ReplayCommit",
                             key: "RegionKey") -> bool:
        """RR18-10: does the future commit's patch for ``key.path``
        CHANGE any line mentioning the region's symbol? The
        coordinate frames of the span check can drift apart (the
        region key is measured in the conflicted worktree / base
        blob; the hunks in the future commit's parent); this scan
        answers the same question by CONTENT — a changed line that
        names the region's function/class is a touch regardless of
        which line number it sits at. Word-bounded; the symbol's
        last path/generic segment only."""
        if self._git is None:
            return False
        name = _region_name(key.name)
        if not name:
            return False
        try:
            patch = self._git._run_raw(  # noqa: SLF001
                ["diff", "--no-color", "--unified=0",
                 f"{commit.parent_oid}..{commit.oid}", "--", key.path]
            ).decode("utf-8", errors="replace")
        except Exception:  # noqa: BLE001 - advisory
            return False
        pat = re.compile(r"\b" + re.escape(name) + r"\b")
        # RR38-07: the PHYSICAL axis — splitlines tears at \x0c/U+2028,
        # and the patch is decoded errors="replace" so exotic bytes
        # survive INTO this scan; a changed line whose symbol-bearing
        # tail sat after a separator lost its +/- prefix and read
        # no-touch, and the caller TRUSTS the no-touch verdict (it
        # skips the future-apply probe — the asymmetric-miss doctrine
        # this rescue exists under). The sibling patch reader
        # (nonconflicting_commit_hunks) is already on this axis.
        for ln in patch.split("\n"):
            if (ln.startswith("+") or ln.startswith("-")) \
                    and not ln.startswith(("+++", "---")):
                if pat.search(ln):
                    return True
        return False

    def _empty_context(self) -> HistoryContext:
        return HistoryContext(
            current_replay_commit=None, source_commit_index=None,
            source_commit_count=0,
            previous_source_commits_touching_file=[],
            future_source_commits_touching_file=[],
            future_source_commits_touching_region=[],
            recent_target_commits_touching_file=[],
        )


# ---------------------------------------------------------------------------
# Step 9: FutureApplyProbe — narrow ECC-lite future-compatibility check
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class FutureApplyResult:
    """The outcome of one future-apply probe.

    ``probed`` is False when the probe didn't run (no future commits, the worktree
    couldn't be created, or the resolved path has no future touches). ``applies``
    is True when the next future commit's patch applies cleanly to the resolved
    file. ``reason`` explains the outcome for the review bundle / journal.
    ``intervening_applied`` (RR-F-44): True when the sequence mode's
    intervening commits applied cleanly, False when one failed (the probe
    is then INCONCLUSIVE — probed=False), None when not in sequence mode.
    """

    probed: bool
    applies: "bool | None"   # RR32-14: None = the check could not run (infra)
    future_commit_subject: str
    reason: str
    intervening_applied: bool | None = None


def future_apply_probe(
    git: "object",
    *,
    resolved_path: str,
    resolved_content: bytes,
    future_commits: list[ReplayCommit],
    max_probes: int = 1,
    mode: str = "path_patch",
    intervening_commits: list[ReplayCommit] | None = None,
    worktree_root: str | Path | None = None,
) -> FutureApplyResult:
    """Check whether the next future source commit's patch applies to the resolution.

    The narrow ECC-lite probe (#history step 9): in a throwaway linked worktree,
    write the resolved file content, then test ``git apply --check`` against the
    next ``max_probes`` future source commits touching the same region. This
    catches the failure mode where a locally valid resolution breaks a *later*
    commit that depends on the same code (e.g. a rename or extension in a later
    replayed commit). Advisory: a failure to probe never blocks the rebase.

    Modes:
    - ``"path_patch"`` (default): path-filter the future commit's patch to
      ``resolved_path`` only. Cheap, but can false-positive when intervening
      source commits touch the same file before the probed future commit (the
      probe state skips those intervening changes, so the future patch may fail
      to apply due to a missing intermediate state, not due to a bad resolution).
      Acceptable as an advisory signal; use cautiously as a hard unattended gate.
    - ``"sequence_patch"``: before testing the future commit, apply intervening
      same-path source commits to the worktree. More accurate but slower. This
      eliminates the false-positive risk from skipped intermediates.

    Args:
        git: a :class:`GitBackend` for the main repo.

    Args:
        git: a :class:`GitBackend` for the main repo.
        resolved_path: the repo-relative path of the resolved file.
        resolved_content: the resolved file's bytes (the candidate's splice).
        future_commits: the ``HistoryContext.future_source_commits_touching_*``
            list (region-preferred, file-fallback), oldest-first.
        max_probes: how many future commits to test (default 1 — just the next).

    Returns a :class:`FutureApplyResult`. When no future commits touch the region
    or the probe can't run, returns ``probed=False`` (the pipeline treats it as
    no-signal).

    ``worktree_root``: when the caller provides a placement root, the
    throwaway probe worktree is created under it (mkdtemp) instead of the
    shared tempdir — the orchestrator passes its session-scoped scratch so a
    crash leftover dies with the run's own state instead of orphaning in the
    tempdir for the seconds the probe is live. Direct callers omit it and
    get the tempdir placement.
    """
    if not future_commits:
        return FutureApplyResult(
            probed=False, applies=True, future_commit_subject="",
            reason="no future source commits touch this region",
        )
    import tempfile

    worktree_path: str | None = None
    worktree_git = None
    is_worktree = False
    try:
        # 1. Validate the path is safe (relative, no .. traversal) before writing.
        rel = Path(resolved_path)
        if rel.is_absolute() or ".." in rel.parts:
            return FutureApplyResult(
                probed=False, applies=True, future_commit_subject="",
                reason=f"unsafe resolved_path: {resolved_path}",
            )

        # 2. Create a throwaway worktree at the current HEAD. Under a caller
        #    placement root the tree lives inside the run's own state (a
        #    crash leftover is swept with it); tempdir only for direct
        #    callers without one.
        from capybase.process_hygiene import scratch_dir
        worktree_path = tempfile.mkdtemp(
            prefix="capybase-futureprobe-",
            dir=scratch_dir(worktree_root),
        )
        try:
            git.add_worktree(worktree_path, detach=True)
            is_worktree = True
        except Exception as exc:  # noqa: BLE001
            return FutureApplyResult(
                probed=False, applies=True, future_commit_subject="",
                reason=f"worktree creation failed: {exc}",
            )

        # 2. Write the resolved file content into the worktree.
        # If resolved_content is None, the resolution DELETED the file — remove
        # it from the worktree so the future-commit patch will fail to apply
        # (testing whether the deletion breaks a later source commit).
        from capybase.git_backend import GitBackend
        worktree_git = GitBackend(worktree_path)
        full_path = Path(worktree_path) / resolved_path
        if resolved_content is None:
            # The resolution deleted this file — remove it from the probe worktree.
            if full_path.exists():
                full_path.unlink()
        else:
            # the backend's write: a write that fails part-way leaves the
            # probe worktree's file as the checkout left it
            from capybase.git_backend import replace_worktree_file
            replace_worktree_file(full_path, resolved_content)

        # 2b. Sequence mode: apply intervening source commits touching the same
        # path before testing the future commit. This eliminates false positives
        # from skipped intermediate states.
        intervening_applied: bool | None = None
        if mode == "sequence_patch" and intervening_commits:
            for ic in intervening_commits:
                ic_patch = git.commit_patch(ic.oid)
                # RR18-11: a MERGE commit under --rebase-merges has
                # no patch in diff-tree's default mode (empty on
                # some git versions, the bare oid line on others) —
                # an oid-only or patch-less buffer is not a patch,
                # and git apply ABORTS on it ('no valid patches
                # found'), killing the whole probe as inconclusive
                # and disarming the lookahead for the rest of the
                # series. Skip it: the merge's content rides its
                # parents' own commits in the series.
                if not ic_patch or not ic_patch.strip() \
                        or b"diff --git" not in ic_patch:
                    continue
                # Apply (not --check) to update the worktree state.
                # RR-F-44: the result is CAPTURED — a silently failed
                # intervening apply left the tree at the bare
                # resolution, the probed commit then failed for the
                # SAME underlying reason, and the probe reported a
                # FALSE "does not apply" that strict modes escalated
                # (the divergence that makes the intermediate fail is
                # usually the resolution being LEGITIMATELY
                # different). A failed intermediate means the probe
                # state could not be built: INCONCLUSIVE (probed=
                # False, the pipeline's no-signal path), never a
                # signal.
                _ir = worktree_git._run(  # noqa: SLF001
                    ["apply", f"--include={resolved_path}"],
                    what="apply intervening",
                    input_bytes=ic_patch,
                )
                if not getattr(_ir, "ok", True):
                    return FutureApplyResult(
                        probed=False, applies=True,
                        future_commit_subject=ic.subject,
                        reason=(
                            f"intervening commit \"{ic.subject}\" did not "
                            "apply to the probe tree — probe inconclusive"
                        ),
                        intervening_applied=False,
                    )
                intervening_applied = True

        # 3. Test each future commit's patch (up to max_probes).
        tested_any = False
        for commit in future_commits[:max_probes]:
            patch = git.commit_patch(commit.oid)
            # RR18-11, the future leg (the twin of the intervening
            # guard above): a patch-less buffer — empty, or the bare
            # oid line some gits print for a merge — is not a patch.
            # Handed to apply --check it aborts ('no valid patches'),
            # and the probe answered "does NOT apply cleanly" for a
            # commit whose patch never existed, which strict modes
            # escalated. Skip it: with nothing testable the probe
            # falls through to the inconclusive no-patch result.
            if not patch or not patch.strip() \
                    or b"diff --git" not in patch:
                continue  # skip commits with no patch (advisory)
            tested_any = True
            applies = worktree_git.check_apply(patch, path_filter=resolved_path)
            if applies is None:
                # RR32-14: the check could not run (a CAPYBASE_GIT_WALL
                # expiry reads rc=-1) — infra, not a verdict; the
                # sibling leg structure-checks and returns inconclusive
                # for exactly this class.
                return FutureApplyResult(
                    probed=False, applies=None,
                    future_commit_subject=commit.subject,
                    reason=(
                        f"future-commit apply check did not run for "
                        f"\"{commit.subject}\" (git wall/infra) — "
                        f"inconclusive, never a regression verdict"
                    ),
                )
            if not applies:
                return FutureApplyResult(
                    probed=True, applies=False,
                    future_commit_subject=commit.subject,
                    reason=(
                        f"future commit \"{commit.subject}\" does NOT apply "
                        f"cleanly to this resolution (the merge may break a "
                        f"later commit depending on the same region)"
                    ),
                )
        if not tested_any:
            # No patch could be extracted — don't report false success.
            return FutureApplyResult(
                probed=False, applies=True, future_commit_subject="",
                reason="no future commit patch could be tested",
                intervening_applied=intervening_applied,
            )
        # All probed patches applied cleanly.
        subj = future_commits[0].subject if future_commits else ""
        return FutureApplyResult(
            probed=True, applies=True, future_commit_subject=subj,
            reason=f"next future commit (\"{subj}\") applies cleanly",
            intervening_applied=intervening_applied,
        )
    except Exception as exc:  # noqa: BLE001 - advisory, never break the rebase
        return FutureApplyResult(
            probed=False, applies=True, future_commit_subject="",
            reason=f"future-apply probe failed: {exc}",
        )
    finally:
        # 4. Clean up the throwaway worktree (always, even on error).
        if worktree_path:
            if is_worktree:
                try:
                    git.remove_worktree(worktree_path, force=True)
                    git.prune_worktrees()
                except Exception:  # noqa: BLE001
                    pass
            # Belt-and-braces: a partially-failed `git worktree remove` must
            # not leak the mount point (libuv-0020's ENOSPC run left 288
            # capybase-futureprobe-* dirs behind — the registration went,
            # the directory stayed). Always rmtree the path last.
            import shutil
            shutil.rmtree(worktree_path, ignore_errors=True)


# ---------------------------------------------------------------------------
# S28-138 Fix B: the replaying commit's non-conflicting hunks as prompt
# context — "what was this edit trying to accomplish", answered from the
# commit's own diff at zero model cost.
# ---------------------------------------------------------------------------

def nonconflicting_commit_hunks(
    git: Any,
    commit_oid: str,
    parent_oid: str,
    path: str,
    conflict_span: tuple[int, int] | None,
    *,
    max_tokens: int = 300,
    replayed_text: str = "",
    base_text: str = "",
) -> str:
    """Render the commit's changes to ``path`` OUTSIDE the conflict region.

    For a conflict unit replayed from ``commit_oid``, the commit's OTHER hunks
    in the same file are the cheapest evidence of the edit's intent (e.g. a
    seconds→milliseconds conversion shows up as ``ttl_ms = ttl * 1000``
    elsewhere in the file) — deterministic, free, and no extra model call.

    Hunks overlapping ``conflict_span`` (the unit's marker_span, 0-based
    inclusive) are dropped — that content is already in the conflict sides.
    Remaining hunks are ordered by proximity to the conflict and rendered as
    compact ``@@ line`` sections of changed lines, truncated at whole-hunk
    boundaries under ``max_tokens``. Advisory: any failure (git unavailable,
    fetch error, empty/binary diff, parse failure) returns "".
    """
    if git is None or not commit_oid or not parent_oid:
        return ""
    try:
        patch = git._run_raw(  # noqa: SLF001 — same accessor the service uses
            ["diff", "--no-color", "--unified=0",
             f"{parent_oid}..{commit_oid}", "--", path]
        ).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - advisory
        return ""
    if not patch or not patch.strip():
        return ""

    # Parse unified=0 hunks: new-side start/count + the changed-line body.
    hunks: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for line in patch.split("\n"):
        if line.startswith("@@"):
            m = re.match(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@", line)
            if not m:
                cur = None
                continue
            start = int(m.group(1))
            count = int(m.group(2)) if m.group(2) else 1
            cur = {"start": start - 1, "count": count, "lines": []}
            hunks.append(cur)
        elif cur is not None and line[:1] in ("+", "-"):
            cur["lines"].append(line)
    hunks = [h for h in hunks if h["lines"]]
    if not hunks:
        return ""

    # Drop hunks overlapping the conflict span (0-based inclusive; the same
    # 1-based→0-based conversion _diff_touches_span uses). RR-N-16: the
    # hunk's @@ start is a line in the COMMIT's post-image while the span
    # lives in the CURRENT worktree file — the two spaces differ by every
    # earlier replayed commit's net delta to this file, so the line check is
    # approximate. The CONTENT signal closes the gap: the unit's replayed
    # side IS this commit's version of the conflict region, so a hunk whose
    # substantial ADDED lines appear there is a conflicting hunk regardless
    # of coordinates. Conservative direction: a shared substantial line
    # over-drops (advisory content loss) rather than presenting a hunk as
    # "outside the conflict" while its content sits inside it.
    _rep_lines = {ln.strip() for ln in replayed_text.split("\n")
                  if len(ln.strip()) >= 4}
    # RR18-12: the symmetric polarity for DELETIONS — a pure
    # deletion hunk (every changed line '-') was skipped by the '+'
    # guard, so under coordinate drift it leaked into the prompt as
    # "changed this file OUTSIDE the conflict" while deleting the
    # conflict region's own lines. A deleted line's preimage lives
    # in the BASE side: '- ' bodies match against the base text.
    _base_lines = {ln.strip() for ln in base_text.split("\n")
                   if len(ln.strip()) >= 4}

    def _overlaps(h: dict[str, Any]) -> bool:
        if conflict_span is None:
            pass
        else:
            lo, hi = conflict_span
            h_lo = h["start"]
            h_hi = h["start"] + max(h["count"] - 1, 0)
            if h_lo <= hi and h_hi >= lo:
                return True
        for ln in h["lines"]:
            if ln.startswith("+"):
                body = ln[1:].strip()
                if len(body) >= 4 and body in _rep_lines:
                    return True
            elif ln.startswith("-"):
                body = ln[1:].strip()
                if len(body) >= 4 and body in _base_lines:
                    return True
        return False

    others = [h for h in hunks if not _overlaps(h)]
    if not others:
        return ""
    if conflict_span is not None:
        others.sort(key=lambda h: abs(h["start"] - conflict_span[0]))

    from capybase.conflict_model import estimate_tokens
    parts: list[str] = [
        "The commit being replayed also changed this file OUTSIDE the "
        "conflict (context for its intent):"
    ]
    used = estimate_tokens(parts[0])
    for h in others:
        # RR57-91: the pipeline is 1-based — the hunk header rides
        # start+1 (the old 0-based header pointed every consumer one
        # line early).
        section = f"@@ line {h['start'] + 1} @@\n" + "\n".join(h["lines"])
        t = estimate_tokens(section)
        if used + t > max_tokens:
            break
        parts.append(section)
        used += t
    if len(parts) == 1:
        return ""
    # RR57-91: commit content is UNTRUSTED DATA riding into the
    # prompt — wrapped like every sibling advisory block (a commit
    # message/diff can carry instruction-shaped text; the header
    # stays outside the wrap). The cargo rides the belt's one
    # helper, not a bare delimiter join: a diff line equal to the
    # END delimiter closed the sealed region mid-cargo and the
    # forged tail read as trusted, and a conflict-marker line rode
    # sealed where the belt redacts it — both redact to the named
    # placeholder now.
    from capybase.model_probes import wrap_untrusted
    return "\n".join(
        [parts[0], wrap_untrusted("\n".join(parts[1:]))])
