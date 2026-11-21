"""The PatchMapper facades (P4): the two entry points the design
defines.

``map_versions`` — given two trees and the changed paths, produce the
source→target correspondence (``mapped_changes`` is always empty here;
the classification is ``map_patch``'s job — RR51-07). Pure:
reads blobs through GitBackend, mutates nothing.

``map_patch`` — join an already-parsed patch (ChangeGroups) with an
already-computed MapReport's file mappings. Milestone 2's transport
rule will extend HERE, never the mapper.

Max line guard: files over ``max_lines`` report their mapping as
skipped (MAPPING_SKIPPED_FILE_TOO_LARGE) rather than stalling shadow
runs (S29-176/C5).
"""

from __future__ import annotations

from capybase.git_backend import GitBackend
from capybase.union_text import file_lines
from capybase.patch_map.classifier import classify_group
from capybase.patch_map.lcs import DiffBudgetExceeded, map_lines, \
    map_lines_tolerant
from capybase.patch_map.types import (
    ChangeGroup,
    FileMapping,
    MapReport,
    MappedChange,
)

MAX_LINES = 20_000


def _ws_tolerant_enabled() -> bool:
    """P2b's flag: whitespace-normalized gap refill in the line mapper
    (reindentation and trailing-whitespace churn locate; content never
    does). Default OFF — the A/B measurement decides promotion."""
    import os

    return os.environ.get("CAPYBASE_PATCH_MAP_WS") == "1"


def _read_lines(git: GitBackend, tree: str, path: str) -> list[str] | None:
    blob = git.read_blob(tree, path)
    if blob is None:
        return None
    # RR36-04 (RF-724): the \r\n|\n axis only — splitlines' extended
    # axis (\x0c, U+2028, ...) split content lines here and in every grid
    # downstream, and the "\n" rejoin DESTROYED the byte while the
    # preimage gate (sharing the same axis) passed self-consistently
    # RR60-04's family completion: the source-version lines feed the
    # obligations' source content — the same carrier law as the
    # target texts in rescue_bundle.
    return file_lines(blob.decode("utf-8", errors="surrogateescape"))


def _file_mapping(
    git: GitBackend, source_tree: str, target_tree: str,
    source_path: str, target_path: str,
) -> tuple[FileMapping, list[str], list[str]]:
    source_lines = _read_lines(git, source_tree, source_path)
    target_lines = _read_lines(git, target_tree, target_path)
    if source_lines is None or target_lines is None:
        return (FileMapping(source_path, target_path, (),
                            skip_reason="file absent on one side"),
                source_lines or [], target_lines or [])
    if len(source_lines) > MAX_LINES or len(target_lines) > MAX_LINES:
        return (FileMapping(source_path, target_path, (),
                            skip_reason="MAPPING_SKIPPED_FILE_TOO_LARGE"),
                source_lines, target_lines)
    try:
        if _ws_tolerant_enabled():
            # P2b: exact first, then the whitespace-normalized refill of
            # the unmatched gaps. Same pair shape; the ws subset rides
            # the FileMapping as evidence (anchors mark the kind; the
            # transport still compares bytes).
            triples = map_lines_tolerant(source_lines, target_lines)
            pairs = tuple((i, j) for i, j, _k in triples)
            ws = tuple((i, j) for i, j, k in triples if k == "ws")
            return (FileMapping(source_path, target_path, pairs,
                                evidence="exact_path+myers_lcs+ws_refill",
                                ws_pairs=ws),
                    source_lines, target_lines)
        pairs = tuple(map_lines(source_lines, target_lines))
    except DiffBudgetExceeded as exc:
        return (FileMapping(source_path, target_path, (),
                            skip_reason=f"diff budget: {exc}"),
                source_lines, target_lines)
    return FileMapping(source_path, target_path, pairs), source_lines, target_lines


def map_versions(
    git: GitBackend, source_tree: str, target_tree: str,
    changed_paths: list[tuple[str | None, str | None]],
) -> MapReport:
    """The correspondence for one commit's changed paths between two
    trees. Each path is an (old, new) pair (either side None for
    created/deleted files)."""
    file_mappings: list[FileMapping] = []
    mapped: list[MappedChange] = []
    for old_path, new_path in changed_paths:
        src_path = old_path or new_path
        assert src_path, "a change group touches at least one path"
        fm, source_lines, target_lines = _file_mapping(
            git, source_tree, target_tree, old_path or src_path,
            new_path or src_path)
        file_mappings.append(fm)
    return MapReport(
        source_tree=source_tree,
        target_tree=target_tree,
        file_mappings=tuple(file_mappings),
        mapped_changes=(),
    )


def map_patch(
    groups: list[ChangeGroup], report: MapReport,
    git: GitBackend, source_tree: str, target_tree: str,
) -> MapReport:
    """Join parsed change groups with the file mappings: the classified
    evidence. Returns an enriched copy of the report."""
    by_source = {fm.source_path: fm for fm in report.file_mappings}
    mapped: list[MappedChange] = []
    for group in groups:
        src_path = group.old_path or group.new_path or ""
        fm = by_source.get(src_path)
        source_lines = _read_lines(git, source_tree, src_path) or []
        tgt_path = fm.target_path if fm else src_path
        target_lines = _read_lines(git, target_tree, tgt_path) or []
        mapped.extend(classify_group(group, fm, source_lines, target_lines))
    return MapReport(
        source_tree=report.source_tree,
        target_tree=report.target_tree,
        file_mappings=report.file_mappings,
        mapped_changes=tuple(mapped),
    )


def shadow_report_for_commit(
    git: GitBackend, commit_oid: str, target_tree: str,
) -> dict | None:
    """The full shadow evidence for one replayed commit: Δ(C^→C) mapped
    against ``target_tree`` (P6a: the target tip; P6b: the rebased
    HEAD), WITH P8's transport eligibility per change. JSON-ready
    (enums normalized), or None when the commit has no line-shaped
    patch (empty/merge). Read-only by construction."""
    import json as _json
    from dataclasses import asdict

    from capybase.patch_map.classifier import classify_group
    from capybase.patch_map.eligibility import (
        EligibilityKind,
        classify_eligibility,
        is_supported,
    )
    from capybase.patch_map.parser import parse_patch

    patch = git.commit_patch(commit_oid)
    if not patch or not patch.strip():
        return None
    groups = parse_patch(patch)
    if not groups:
        return None
    # RR16-38: ~1^{tree} — the field's name and its sibling
    # target_tree are TREE oids; the bare ^ handed map_versions the
    # parent COMMIT oid (reads still resolved through commit:path,
    # but the RECORDED identity was the wrong kind, and any
    # source_tree == target_tree parity check could never fire).
    # The blueprint's ^{tree} was WRONG a second way — it resolves
    # the commit's OWN tree (the post-state), not the parent's.
    parent = git._run(
        ["rev-parse", "--verify", f"{commit_oid}~1^{{tree}}"],
        what="shadow commit parent")
    # RR15-21: a ROOT commit (no parent) maps against git's canonical
    # EMPTY TREE — commit_patch's diff-tree --root already supports
    # roots; the old hard None aborted the whole report.
    source_tree = (parent.stdout.strip() if parent.ok
                   else git.empty_tree_oid())
    # RR24-53: peel the target the same way — the production
    # callers pass head_oid() (a COMMIT); unpeeled, the report
    # recorded a commit oid under target_tree and every
    # source_tree == target_tree parity check could never fire
    # (the sibling disease RR16-38 fixed for the source side).
    # ^{tree} of an already-tree oid is itself — trees pass
    # through unchanged.
    tres = git._run(
        ["rev-parse", "--verify", f"{target_tree}^{{tree}}"],
        what="shadow target tree")
    resolved_target = (tres.stdout.strip() if tres.ok
                       else target_tree)
    report = map_versions(
        git, source_tree, resolved_target,
        [(g.old_path, g.new_path) for g in groups])
    by_source = {fm.source_path: fm for fm in report.file_mappings}
    mapped = []
    eligibility_counts: dict[str, int] = {}
    for group in groups:
        src_path = group.old_path or group.new_path or ""
        fm = by_source.get(src_path)
        tgt_path = fm.target_path if fm else src_path
        source_lines = (_read_lines(git, source_tree, src_path) or [])
        target_lines = (_read_lines(git, target_tree, tgt_path) or [])
        mcs = classify_group(group, fm, source_lines, target_lines)
        mapped.extend(mcs)
        for hc, mc in zip(group.changes, mcs):
            supported = is_supported(mc, group)
            if supported.kind is EligibilityKind.UNSUPPORTED:
                e = supported
            else:
                e = classify_eligibility(mc, hc, target_lines)
            eligibility_counts[e.kind.value] = \
                eligibility_counts.get(e.kind.value, 0) + 1
    enriched = MapReport(
        source_tree=report.source_tree,
        target_tree=report.target_tree,
        file_mappings=report.file_mappings,
        mapped_changes=tuple(mapped),
    )
    d = asdict(enriched)
    d["counts_by_kind"] = enriched.counts_by_kind()
    d["eligibility_counts"] = eligibility_counts

    def _enum_default(o):
        if hasattr(o, "value") and hasattr(o, "name"):
            return o.value
        raise TypeError(repr(o))

    return _json.loads(_json.dumps(d, default=_enum_default))


def rescue_bundle(
    git: GitBackend, commit_oid: str, target_tree: str,
) -> tuple[list[ChangeGroup], dict[str, list], dict[str, str],
           dict[str, bytes]] | None:
    """Everything the conflict rescue's plan_transport needs for one
    stopped commit, read from the repo (P10): (groups, mapped-by-path,
    target texts, target raw bytes), or None when the commit has no
    line-shaped patch. Read-only."""
    from capybase.patch_map.parser import parse_patch

    patch = git.commit_patch(commit_oid)
    if not patch or not patch.strip():
        return None
    groups = parse_patch(patch)
    if not groups:
        return None
    # RR17-17 (RR16-38's sibling law): the parent's TREE, not the
    # parent COMMIT — the bare ^ handed map_versions a commit oid
    # where a tree belongs (reads resolved through commit:path, but
    # the recorded identity is the wrong KIND); ~1^{tree} peels the
    # first parent to its tree. The report's OWN ^{tree} form (the
    # blueprint's) would resolve the commit's OWN tree — the
    # post-state — not the parent's.
    parent = git._run(
        ["rev-parse", "--verify", f"{commit_oid}~1^{{tree}}"],
        what="rescue commit parent")
    # RR15-21: root commits map against the EMPTY TREE (the shadow
    # sibling's law) — the hard None aborted rescue on the very first
    # commit of a repository or orphaned branch.
    source_tree = (parent.stdout.strip() if parent.ok
                   else git.empty_tree_oid())
    # RR24-53: the shadow sibling's peel — both recorded trees are
    # TREE oids or the parity checks and the JSON audit contract
    # lie about the object kind.
    tres = git._run(
        ["rev-parse", "--verify", f"{target_tree}^{{tree}}"],
        what="rescue target tree")
    resolved_target = (tres.stdout.strip() if tres.ok
                       else target_tree)
    report = map_versions(
        git, source_tree, resolved_target,
        [(g.old_path, g.new_path) for g in groups])
    enriched = map_patch(groups, report, git, source_tree,
                         resolved_target)
    mapped_by_path: dict[str, list] = {}
    for mc in enriched.mapped_changes:
        mapped_by_path.setdefault(mc.source_path, []).append(mc)
    target_texts: dict[str, str] = {}
    target_bytes: dict[str, bytes] = {}
    for fm in report.file_mappings:
        for path in {fm.source_path, fm.target_path}:
            if path and path not in target_bytes:
                blob = git.read_blob(target_tree, path)
                if blob is not None:
                    target_bytes[path] = blob
                    # RR60-04's family completion: the target texts
                    # feed BOTH the transport landing's writes AND
                    # the lineage consult's digest input (the RR60-04
                    # digest pair cannot match for carrier files
                    # while this seat mints).
                    target_texts[path] = blob.decode(
                        "utf-8", errors="surrogateescape")
    return groups, mapped_by_path, target_texts, target_bytes
