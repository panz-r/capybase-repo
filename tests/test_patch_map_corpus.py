"""P5: the patch-map synthetic corpus (S29-175's ~20-30 targeted cases)
and the two properties (the S==T baseline invariant; the metamorphic
outside-insertion property).

Each case builds a REAL repo: the base commit is S, the feat commit is
S', the main tip is T — then runs the production pipeline
(commit_patch -> parse_patch -> map_versions -> map_patch) and asserts
the per-change classifications.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from capybase.git_backend import GitBackend
from capybase.patch_map import MappingKind, map_patch, map_versions, \
    parse_patch
from tests.conftest import git


def _cycle(tmp_path: Path, name: str, s_lines: list[str],
           feat_lines: list[str], t_lines: list[str]):
    """S = the base commit, S' = the feat commit, T = the main tip.
    Returns the enriched MapReport for the feat commit's patch."""
    repo = tmp_path / f"r-{name}"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("".join(f"{l}\n" for l in s_lines))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("".join(f"{l}\n" for l in feat_lines))
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S' (feat)")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("".join(f"{l}\n" for l in t_lines))
    git(repo, "add", "-A")
    # T == S is a legitimate case (the identity shapes): no-op commit —
    # but a REAL failure must not masquerade as one: the tree must be
    # clean either way
    git(repo, "commit", "-qm", "T (main)", check=False)
    dirty = git(repo, "status", "--porcelain").stdout.strip()
    assert not dirty, f"T commit failed for real: {dirty}"
    tip = git(repo, "rev-parse", "HEAD").stdout.strip()
    g = GitBackend(repo)
    groups = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, f"{head}^", tip,
        [(grp.old_path, grp.new_path) for grp in groups])
    return map_patch(groups, report, g, f"{head}^", tip)


# the canonical four-line file used by most cases
BASE = ["a", "b", "c", "d", "e"]

_CASES = [
    # (name, S, S', T, expected kinds in order)
    ("identity-replace",
     BASE, ["a", "B", "c", "d", "e"], BASE,
     [MappingKind.EXACT]),
    ("identity-delete",
     BASE, ["a", "c", "d", "e"], BASE,
     [MappingKind.EXACT]),
    ("identity-insert",
     BASE, ["a", "X", "b", "c", "d", "e"], BASE,
     [MappingKind.TWO_SIDED_ANCHOR]),
    ("shifted-lines",
     BASE,
     ["a", "X", "c"],
     ["top1", "top2", "top3", "a", "b", "c", "d", "e"],
     # the replaced/deleted lines SURVIVE in T -> the strongest evidence
     [MappingKind.EXACT, MappingKind.EXACT]),
    ("surrounding-insert-above",
     BASE,
     ["a", "NEW", "b", "c", "d", "e"],
     ["a", "up1", "up2", "b", "c", "d", "e"],
     [MappingKind.TWO_SIDED_ANCHOR]),
    ("target-inserts-between-anchors-widens",
     BASE,
     ["a", "b", "NEW", "c", "d", "e"],
     ["a", "b", "up1", "up2", "up3", "c", "d", "e"],
     [MappingKind.TWO_SIDED_ANCHOR]),
    ("deleted-context-above",
     BASE,
     ["a", "b", "EDIT", "d", "e"],
     ["a", "c", "d", "e"],
     # the replaced line ("c") survives in T -> EXACT
     [MappingKind.EXACT]),
    ("deleted-context-below",
     BASE,
     ["a", "b", "c", "EDIT", "e"],
     ["a", "b", "c", "e"],
     # the replaced line ("d") is gone from T -> the anchors decide
     [MappingKind.TWO_SIDED_ANCHOR]),
    ("duplicate-anchor-lines",
     ["x = 1", "x = 1", "mid", "x = 1", "x = 1"],
     ["x = 1", "x = 1", "mid", "NEW", "x = 1", "x = 1"],
     ["x = 1", "x = 1", "mid", "x = 1", "x = 1"],
     [MappingKind.AMBIGUOUS]),
    ("repeated-block",
     ["fn f():", "return 1", "", "fn g():", "return 1", ""],
     ["fn f():", "return 1", "", "fn g():", "return 2", "trace", ""],
     ["fn f():", "return 1", "", "fn g():", "return 1", ""],
     [MappingKind.AMBIGUOUS]),
    ("source-line-deleted-on-target",
     BASE,
     ["a", "c", "d", "e"],
     ["a", "b-modified", "c", "d", "e"],
     # "b" was REWRITTEN on target (not deleted) -> it does not survive;
     # the surviving neighbors a/c bracket the deletion
     [MappingKind.TWO_SIDED_ANCHOR]),
    ("target-modifies-the-deleted-line",
     BASE,
     ["a", "c", "d", "e"],           # feat deletes "b"
     ["a", "B-REWRITTEN", "c", "d", "e"],
     [MappingKind.TWO_SIDED_ANCHOR]),
    ("two-sided-anchor",
     ["def f():", "    one()", "    two()", "    three()"],
     ["def f():", "    one()", "    NEW()", "    two()", "    three()"],
     ["def f():", "    pre()", "    one()", "    mid()", "    two()",
      "    three()"],
     [MappingKind.TWO_SIDED_ANCHOR]),
    ("file-start-anchor-rewritten-on-target",
     ["first", "b", "c"],
     ["NEW", "first", "b", "c"],
     ["first-changed", "b", "c"],
     # the only in-file neighbor ("first") was rewritten on target —
     # honestly unmapped (v0 has no whitespace/fuzzy anchor matching)
     [MappingKind.UNMAPPED]),
    ("file-end-anchor-rewritten-on-target",
     ["a", "b", "last"],
     ["a", "b", "last", "NEW"],
     ["a", "b", "last-changed"],
     [MappingKind.UNMAPPED]),
    ("reversed-anchors",
     ["head", "A-line", "B-line", "tail"],
     ["head", "A-line", "NEW", "B-line", "tail"],
     # the target REORDERS A/B: the LCS can only keep one of them, so
     # the insertion degrades to ONE_SIDED on the surviving side
     ["head", "B-line", "A-line", "tail"],
     [MappingKind.ONE_SIDED_ANCHOR]),
    ("empty-source-file-both-empty",
     [], ["only"], [],
     [MappingKind.ONE_SIDED_ANCHOR]),
]


@pytest.mark.parametrize(
    "name,s_lines,feat_lines,t_lines,expected", _CASES,
    ids=[c[0] for c in _CASES])
def test_corpus_case(tmp_path, name, s_lines, feat_lines, t_lines,
                     expected):
    report = _cycle(tmp_path, name, s_lines, feat_lines, t_lines)
    kinds = [mc.mapping_kind for mc in report.mapped_changes]
    assert kinds == expected, (
        f"{name}: " + str([
            (mc.operation.value, mc.mapping_kind.value, mc.reject_reason)
            for mc in report.mapped_changes]))


def test_corpus_binary_rejection(tmp_path):
    repo = tmp_path / "r-bin"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "keep.txt").write_text("keep\n")
    (repo / "img.bin").write_bytes(b"\x00\x01")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "img.bin").write_bytes(b"\x00\x02\x03")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: binary change")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    (repo / "img.bin").write_bytes(b"\x00\x09")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: binary diverged")
    g = GitBackend(repo)
    groups = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, f"{head}^", "HEAD",
        [(grp.old_path, grp.new_path) for grp in groups])
    enriched = map_patch(groups, report, g, f"{head}^", "HEAD")
    # binary groups carry no line changes -> no MappedChange for them
    # (the parser flagged the group; the report is silent by design)
    assert not [m for m in enriched.mapped_changes
                if m.source_path == "img.bin"]


def test_corpus_file_absent_in_target(tmp_path):
    repo = tmp_path / "r-abs"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("a\nb\n")
    (repo / "doomed.py").write_text("x\ny\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "doomed.py").write_text("x\nEDIT\ny\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: edit the doomed file")
    head = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "main")
    git(repo, "rm", "-q", "doomed.py")
    git(repo, "commit", "-qm", "main: deleted the file")
    g = GitBackend(repo)
    groups = parse_patch(g.commit_patch(head))
    report = map_versions(
        g, f"{head}^", "HEAD",
        [(grp.old_path, grp.new_path) for grp in groups])
    enriched = map_patch(groups, report, g, f"{head}^", "HEAD")
    mc = next(m for m in enriched.mapped_changes
              if m.source_path == "doomed.py")
    assert mc.mapping_kind is MappingKind.UNMAPPED
    assert mc.reject_reason == "file absent on one side"


def test_property_s_equals_t_every_span_identical(tmp_path):
    """THE baseline invariant, mapping-layer form: when T == S, every
    change's target span equals its source span — EXACT for
    deletions/replacements, TWO_SIDED for interior insertions."""
    shapes = [
        (["a", "b", "c"], ["a", "B", "c"]),
        (["a", "b", "c"], ["a", "c"]),
        (["a", "b", "c"], ["a", "b", "c", "d"]),
        (["a", "b", "c"], ["A1", "A2", "a", "b", "c", "Z1", "Z2"]),
    ]
    for i, (s_lines, feat_lines) in enumerate(shapes):
        report = _cycle(tmp_path, f"prop{i}", s_lines, feat_lines, s_lines)
        assert report.mapped_changes
        for mc in report.mapped_changes:
            assert mc.target_span == mc.source_span, (i, mc)
            assert mc.reject_reason is None, (i, mc)


def test_property_metamorphic_outside_insertion(tmp_path):
    """THE metamorphic property: inserting unrelated target lines ABOVE
    the mapped region shifts the anchors by exactly the insertion count —
    the same logical region, only translated."""
    # the edit REPLACES c with NEW (delete+insert) — the deletion's
    # survival in T makes it EXACT, whose real span is the property's
    # cleanest witness
    s_lines = ["a", "b", "c", "d", "e"]
    feat_lines = ["a", "b", "NEW", "d", "e"]
    base_report = _cycle(tmp_path, "meta-base", s_lines, feat_lines,
                         s_lines)
    shifted_t = ["u1", "u2", "u3"] + s_lines
    shifted_report = _cycle(tmp_path, "meta-shift", s_lines, feat_lines,
                            shifted_t)
    assert len(base_report.mapped_changes) == \
        len(shifted_report.mapped_changes) == 1
    base_mc = base_report.mapped_changes[0]
    shift_mc = shifted_report.mapped_changes[0]
    assert base_mc.mapping_kind is MappingKind.EXACT
    assert shift_mc.mapping_kind is MappingKind.EXACT
    assert (shift_mc.target_span.start - base_mc.target_span.start) == 3
    assert (shift_mc.target_span.end - base_mc.target_span.end) == 3
    # the anchor EVIDENCE names the same source lines, shifted targets
    base_sides = {a.side: a.source_line for a in base_mc.anchors}
    shift_sides = {a.side: a.source_line for a in shift_mc.anchors}
    assert base_sides == shift_sides


def test_block_uniqueness_consecutive_identical_lines(tmp_path):
    """EXACT uniqueness is per BLOCK: deleting a run of three identical
    lines is uniquely located as a block even though each line
    duplicates its neighbor — M2's delete unit is the run."""
    report = _cycle(
        tmp_path, "block-uniq",
        ["fn f():", "pass", "pass", "pass", "done"],
        ["fn f():", "done"],                       # feat deletes the run
        ["fn f():", "pass", "pass", "pass", "done"],  # T == S
    )
    assert len(report.mapped_changes) == 1
    mc = report.mapped_changes[0]
    assert mc.mapping_kind is MappingKind.EXACT
    assert mc.target_span == mc.source_span
