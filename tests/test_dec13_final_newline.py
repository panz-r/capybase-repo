"""A change that adds or removes a file's final newline is not transported.

Git marks a file whose last line stands without a newline with a line of
its own, ``\\ No newline at end of file``. The parser skips that line as a
marker, never a line — so a commit whose whole effect is to add the final
newline parsed as a replace whose deleted and inserted lines were equal.
The region matched the preimage, the plan read TRANSPORTABLE, the
materializer wrote the target's lines under the target's own terminator,
and the landed file was the target's own bytes: the change went nowhere
and the ledger called it transported.
"""

from __future__ import annotations

from capybase.git_backend import GitBackend
from capybase.patch_map import parse_patch
from capybase.patch_map.eligibility import (
    EligibilityKind,
    EligibilityReason,
    classify_eligibility,
)
from capybase.patch_map.residual import RESIDUAL_REASONS
from capybase.patch_map.transport import TransportVerdict, materialize
from capybase.patch_map.types import (
    ChangeOp,
    HunkChange,
    MappingKind,
    MappedChange,
    Span,
)
from tests.conftest import git
from tests.test_patch_map_transport import _build, _Flow

_HEAD = "diff --git a/f b/f\n--- a/f\n+++ b/f\n"
_MARKER = "\\ No newline at end of file\n"


def _flips(hunk: str) -> list[bool]:
    [group] = parse_patch(_HEAD + hunk)
    return [change.flips_final_newline for change in group.changes]


def _main_tree(repo) -> str:
    return git(repo, "rev-parse", "main^{tree}").stdout.strip()


def test_the_marker_is_read_for_the_side_it_stands_under():
    """The marker says which side's last line stands without a newline:
    after a deleted line the old file's, after an inserted line the new
    file's, after a context line both. A change whose two sides disagree
    adds or removes the file's final newline."""
    # adds the final newline
    assert _flips("@@ -1 +1 @@\n-x\n" + _MARKER + "+x\n") == [True]
    # removes it
    assert _flips("@@ -1 +1 @@\n-x\n+x\n" + _MARKER) == [True]
    # a replace at the end of a file that lacks the newline on both sides
    assert _flips("@@ -1 +1 @@\n-x\n" + _MARKER + "+y\n" + _MARKER) == [False]
    # a context line under the marker: both files end without a newline
    assert _flips("@@ -1,2 +1,2 @@\n-a\n+b\n z\n" + _MARKER) == [False]
    # the line that lacked the newline is deleted: the file gains one
    assert _flips("@@ -1,2 +1 @@\n a\n-b\n" + _MARKER) == [True]
    # the inserted line becomes the unterminated last line
    assert _flips("@@ -1 +1,2 @@\n a\n+b\n" + _MARKER) == [True]
    # both files terminated: an ordinary replace
    assert _flips("@@ -1 +1 @@\n-a\n+b\n") == [False]


def test_a_change_that_flips_the_final_newline_is_blocked():
    """Its deleted and inserted lines are equal, so the target region
    matches the preimage and it read APPLY. It is BLOCKED, and it is no
    residual either: a terminator is not a line, and the micro-three-way
    carries lines — the whole commit takes the replay path."""
    span = Span(2, 2)
    change = HunkChange(
        op=ChangeOp.REPLACE, source_span=span, target_span=span,
        deleted_lines=("x",), inserted_lines=("x",),
        flips_final_newline=True)
    mapped = MappedChange(
        change_id="f:replace", source_path="f", source_span=span,
        target_path="f", target_span=span, operation=ChangeOp.REPLACE,
        anchors=(), mapping_kind=MappingKind.TWO_SIDED_ANCHOR,
        reject_reason=None)
    e = classify_eligibility(mapped, change, ["a", "x"])
    assert e.kind is EligibilityKind.BLOCKED
    assert e.reason is EligibilityReason.FINAL_NEWLINE_FLIP
    assert EligibilityReason.FINAL_NEWLINE_FLIP not in RESIDUAL_REASONS


def test_a_commit_that_flips_the_final_newline_is_ineligible(tmp_path):
    """Through the production flow, on a real patch: the target equals
    the commit's parent, so the region matched and the plan read
    TRANSPORTABLE. It reads INELIGIBLE now, with the flip as its reason."""
    for name, base, feat in (("nl-add", "x\ny", "x\ny\n"),      # adds it
                             ("nl-rm", "x\ny\n", "x\ny")):      # removes it
        repo = _build(tmp_path, name, base, feat, base)
        plan, target_texts, _ = _Flow(repo).plan_against(_main_tree(repo))
        assert target_texts["f.py"] == base
        assert plan.verdict is TransportVerdict.INELIGIBLE_WHOLE_COMMIT, (base, feat)
        assert plan.reject_reason is EligibilityReason.FINAL_NEWLINE_FLIP


def test_an_ordinary_change_at_the_end_of_an_unterminated_file_is_transportable(tmp_path):
    """Both sides without the newline: a replace of the last line is an
    ordinary transport, and the landed file keeps its missing newline."""
    repo = _build(tmp_path, "nl-keep", "x\nold", "x\nnew", "x\nold")
    tree = _main_tree(repo)
    plan, target_texts, _ = _Flow(repo).plan_against(tree)
    assert plan.verdict is TransportVerdict.TRANSPORTABLE, plan.reject_reason
    landed = materialize(plan, target_texts,
                         {"f.py": GitBackend(repo).read_blob(tree, "f.py")})
    assert landed == {"f.py": "x\nnew"}
