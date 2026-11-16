"""Tests for whole-file modify/delete conflict handling.

The case: one side of a rebase DELETES a file/module, the other MODIFIES it. Git
reports this as a modify/delete conflict (modes ``AU``/``UA``) with NO
``<<<<<<<`` markers and NO stage blob for the deleting side. Capybase used to
escalate it as "unsupported conflict mode"; now it extracts a single
``whole_file`` unit (``marker_span=None``) and routes it through the existing
modify/delete machinery (structural → block-capture).

These tests cover the pure pieces (the ``direction()`` classification for a
whole-file delete, the orchestrator's ``_is_whole_file_delete`` /
``_resolved_buffer`` helpers, the verifier's None-span tolerance) plus the
extractor producing the right unit from a real modify/delete index.
"""

from __future__ import annotations

from pathlib import Path

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.merge_intent import direction
from capybase.orchestrator import _is_whole_file_delete, _resolved_buffer
from capybase.structural_resolver import _accept_deletion
from capybase.verification import _has_whole_file_span

from tests.conftest import git


# ---------------------------------------------------------------------------
# merge_intent.direction: a whole-file delete vs. modify classifies as modify/delete
# ---------------------------------------------------------------------------


def test_direction_whole_file_delete_upstream():
    """Upstream deleted the whole file (empty current); replayed modified it."""
    base = "def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    current = ""  # upstream deleted
    replayed = "def alpha():\n    return 11\n\ndef beta():\n    return 2\n"
    d = direction(base, current, replayed)
    assert d.kind == "modify_delete"
    assert d.deleting_side == "current"
    assert d.current == "deleted"


def test_direction_whole_file_delete_replayed():
    """The mirror: replayed deleted, upstream modified (the UA case)."""
    base = "def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    current = "def alpha():\n    return 99\n\ndef beta():\n    return 2\n"
    replayed = ""  # replayed deleted
    d = direction(base, current, replayed)
    assert d.kind == "modify_delete"
    assert d.deleting_side == "replayed"
    assert d.replayed == "deleted"


def test_structural_delete_side_declines_when_keeper_modified():
    """A modify/delete's auto-accept depends on HOW MUCH the keeper modified.

    A SUBSTANTIALLY modified keeper (>2 changed lines) is never auto-resolved
    — accepting the deletion could drop real work, so the rule declines and
    block-capture/the LLM decides. A keeper with only a minor tweak (≤2
    changed lines) IS superseded by a substantial deletion (≥5 removed base
    lines): the deletion is the dominant intent and the keeper's tweak is
    collateral the deleting branch accounted for (protobuf-0053: a 1-line
    _WIN32→_MSC_VER rename used to block a 23-line include-block cleanup).
    """
    base = "def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    current = ""  # deleted (5 base lines removed)
    # Minor keeper modification: 1 changed line ≤ 2 → relaxation accepts.
    minor = "def alpha():\n    return 11\n\ndef beta():\n    return 2\n"
    assert _accept_deletion(base, current, minor) == current
    # Substantial keeper modification: 3 changed lines > 2 → decline (None);
    # the deletion intent and the modification intent need a real decision.
    major = (
        "def alpha():\n    return 11\n    extra = 2\n\ndef beta():\n    return 22\n"
    )
    assert _accept_deletion(base, current, major) is None


def test_structural_delete_side_accepts_when_keeper_unchanged():
    """When the keeper kept base verbatim, the deletion is safe to accept."""
    base = "def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    current = ""  # deleted
    replayed = base  # unchanged
    res = _accept_deletion(base, current, replayed)
    assert res is not None
    assert res == current  # the deleter's (empty) text


# ---------------------------------------------------------------------------
# Orchestrator helpers: _is_whole_file_delete + _resolved_buffer
# ---------------------------------------------------------------------------


def _unit(*, kind="whole_file", span=None, resolved="", base_text="x"):
    return ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        conflict_type="AU", unit_id="u", unit_kind=kind, marker_span=span,
        base=ConflictSide(label="BASE", text=base_text),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="y"),
        original_worktree_text=base_text,
    )


def _cand(resolved: str):
    from capybase.conflict_model import CandidateResolution

    return CandidateResolution(
        candidate_id="u:c", unit_id="u", model_name="fake",
        prompt_version="v", resolved_text=resolved,
    )


def test_is_whole_file_delete_true_for_empty_whole_file_resolution():
    u = _unit(span=None, resolved="")
    assert _is_whole_file_delete([(u, _cand(""))]) is True


def test_is_whole_file_delete_false_for_keep_block():
    """A non-empty whole-file resolution (keep_block) is NOT a delete."""
    u = _unit(span=None, resolved="def kept():\n    pass\n")
    assert _is_whole_file_delete([(u, _cand("def kept():\n    pass\n"))]) is False


def test_is_whole_file_delete_false_for_marker_unit():
    """A marker-block unit (even with empty resolution) is not a whole-file delete."""
    u = _unit(kind="text_marker_block", span=(0, 2), resolved="")
    assert _is_whole_file_delete([(u, _cand(""))]) is False


def test_resolved_buffer_returns_candidate_text_for_whole_file():
    """A whole_file unit's resolved text IS the file — no splicing."""
    u = _unit(span=None)
    text = "def kept():\n    return 1\n"
    buf = _resolved_buffer(u.original_worktree_text, [(u, _cand(text))])
    assert buf == text


def test_resolved_buffer_returns_empty_for_accept_deletion():
    """accept_deletion → empty resolved text → empty buffer (the file is removed)."""
    u = _unit(span=None)
    buf = _resolved_buffer(u.original_worktree_text, [(u, _cand(""))])
    assert buf == ""


def test_resolved_buffer_splices_marker_units_normally():
    """A marker unit still splices into the marker-laden original."""
    original = "a\n<<<<<<<\nold\n=======\nnew\n>>>>>>>\nb\n"
    u = ConflictUnit(
        session_id="s", step_index=1, path="m.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        marker_span=(1, 5),
        base=ConflictSide(label="BASE", text="old"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="old"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="new"),
        original_worktree_text=original,
    )
    buf = _resolved_buffer(original, [(u, _cand("merged"))])
    assert buf == "a\nmerged\nb\n"


# ---------------------------------------------------------------------------
# Verifier: None-span tolerance
# ---------------------------------------------------------------------------


def test_has_whole_file_span_detects_none():
    assert _has_whole_file_span([((0, 2), "x"), (None, "y")]) is True


def test_has_whole_file_span_false_for_all_marker_spans():
    assert _has_whole_file_span([((0, 2), "x"), ((3, 5), "y")]) is False


# ---------------------------------------------------------------------------
# Extractor: a real modify/delete index yields one whole_file unit
# ---------------------------------------------------------------------------


def _build_au_repo(repo: Path) -> str:
    """A repo stopped at an AU modify/delete: main deleted m.py, feat modified it."""
    base = "def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    (repo / "m.py").write_text(base)
    git(repo, "add", "m.py")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    # main DELETES the module.
    git(repo, "rm", "m.py")
    git(repo, "commit", "-q", "-m", "main: delete module")
    # feat MODIFIES it (replayed side).
    git(repo, "checkout", "-q", "feat")
    (repo / "m.py").write_text(
        "def alpha():\n    return 11\n\ndef beta():\n    return 2\n\ndef gamma():\n    return 3\n"
    )
    git(repo, "add", "m.py")
    git(repo, "commit", "-q", "-m", "feat: modify module")
    # Rebase feat onto main → AU conflict.
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected a modify/delete conflict"
    return "m.py"


def test_extractor_builds_whole_file_unit_for_au(repo: Path):
    """An AU modify/delete yields one whole_file unit with the right shape."""
    from capybase.conflict_extractor import ConflictExtractor
    from capybase.git_backend import GitBackend

    path = _build_au_repo(repo)
    g = GitBackend(repo)
    ex = ConflictExtractor(g)
    unmerged = g.list_unmerged_paths()
    assert len(unmerged) == 1
    entry = unmerged[0]
    assert entry.mode == "AU"  # stages 1 + 3 (current/upstream absent = deleter)

    units = ex.extract_file_units(path, 1, "s", unmerged=entry)
    assert len(units) == 1
    u = units[0]
    assert u.unit_kind == "whole_file"
    assert u.marker_span is None
    assert u.conflict_type == "AU"
    # The deleting side (current/upstream) is empty; the keeper (replayed) holds
    # the modified content; base holds the pre-delete content.
    assert u.current.text == ""
    assert "gamma" in u.replayed.text  # feat's modification
    assert "def beta" in u.base.text
    # merge_direction is populated → block-capture's gate can fire.
    md = u.structural_metadata["merge_direction"]
    assert md["kind"] == "modify_delete"
    assert md["deleting_side"] == "current"
    assert u.replayed.text == u.original_worktree_text  # git left the keeper in tree


def test_extractor_builds_whole_file_unit_for_ua(repo: Path):
    """The mirror: UA (replayed deleted, upstream modified)."""
    from capybase.conflict_extractor import ConflictExtractor
    from capybase.git_backend import GitBackend

    base = "def alpha():\n    return 1\n\ndef beta():\n    return 2\n"
    (repo / "m.py").write_text(base)
    git(repo, "add", "m.py")
    git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    # main MODIFIES.
    (repo / "m.py").write_text("def alpha():\n    return 99\n\ndef beta():\n    return 2\n")
    git(repo, "add", "m.py")
    git(repo, "commit", "-q", "-m", "main: modify module")
    # feat DELETES (replayed side).
    git(repo, "checkout", "-q", "feat")
    git(repo, "rm", "m.py")
    git(repo, "commit", "-q", "-m", "feat: delete module")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0

    g = GitBackend(repo)
    ex = ConflictExtractor(g)
    unmerged = g.list_unmerged_paths()
    entry = unmerged[0]
    assert entry.mode == "UA"  # stages 1 + 2 (replayed absent = deleter)
    units = ex.extract_file_units("m.py", 1, "s", unmerged=entry)
    u = units[0]
    assert u.unit_kind == "whole_file"
    assert u.conflict_type == "UA"
    assert u.replayed.text == ""  # replayed deleted
    assert "return 99" in u.current.text  # upstream modified (keeper)
    md = u.structural_metadata["merge_direction"]
    assert md["kind"] == "modify_delete"
    assert md["deleting_side"] == "replayed"


def test_policy_supports_au_ua_modes():
    """The fixed supported-mode set must include AU/UA so modify/delete
    paths are not skipped as 'unsupported conflict mode'."""
    from capybase.policy import SUPPORTED_CONFLICT_MODES

    assert "AU" in SUPPORTED_CONFLICT_MODES
    assert "UA" in SUPPORTED_CONFLICT_MODES


def _sc_unit(cur: str, rep: str) -> "ConflictUnit":
    return ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        conflict_type="UU", unit_id="a.py:1:0", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x = 1"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", marker_span=(0, 2),
    )


def test_side_candidates_drop_empty_sides():
    """s27-72: an empty side anywhere is a modify/delete DECISION — the
    side-pick/portfolio rungs must not propose it (empty text passes
    verify_file vacuously and converts an adjudicated KEEP into a delete)."""
    from capybase.orchestrator import _whole_file_side_candidates
    units = [_sc_unit("", "def kept(): pass")]
    out = dict(_whole_file_side_candidates(units))
    # the empty (current) side is dropped entirely
    assert "current" not in out
    assert "replayed" in out
    # both-sides-present file still yields both
    both = dict(_whole_file_side_candidates([_sc_unit("a", "b")]))
    assert set(both) == {"current", "replayed"}


def test_rr26_19_residual_append_keeper_falls_to_insertion_within_deletion():
    """RR26-19's gate-caught residual (fails pre-residual-fix): once a
    substantive-base APPEND classified "modified" (RR26-19's own law —
    a 9-line import base is not near-empty), the delete_side
    relaxation swallowed the flask-0006 shape — a keeper whose entire
    diff vs base is ONE INSERTED line inside the deleting side's span.
    The relaxation now requires the keeper to have DROPPED a base line
    (a rewrite — protobuf-0053's 1-line rename collateral to a
    23-line cleanup); a pure-append keeper declines here so the finer
    ladder rung (insertion_within_deletion: keep the deletion AND
    rescue the self-contained insertion) decides."""
    base = "\n".join([
        "import os", "import sys", "import typing", "import json",
        "import logging", "import functools", "import collections",
        "", "def app():", "    return 1", ""])
    deleter = "import json\n\ndef app():\n    return 1\n"   # 6 lines gone
    append_keeper = base.replace(
        "import json\n", "import json\nimport urllib.parse\n")
    # the pure-append keeper (dropped ZERO base lines) declines the
    # relaxation — the insertion survives the deletion downstream
    assert _accept_deletion(base, deleter, append_keeper) is None
    # the rewrite keeper (a 1-line replace — the protobuf-0053 shape)
    # LAW-MOVED (RR57-54): this leg's rewrite sits OUTSIDE the deleter's
    # deleted span (the import block) — `def app`/`return 1` are lines
    # the deleter KEPT — the exact out-of-span edit the report named:
    # accepting the deletion silently dropped a real adjacent change
    # one rung after delete_side's contract said the LLM must judge.
    # It declines now; the in-span 0053 shape (the rename INSIDE the
    # deleted block) still supersedes (pinned in the RR57 wave file).
    rewrite_keeper = base.replace("    return 1\n", "    return 11\n")
    assert _accept_deletion(base, deleter, rewrite_keeper) is None
