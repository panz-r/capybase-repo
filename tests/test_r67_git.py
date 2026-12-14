"""Pins for the git-backend cards of this batch (synthetic content only).

Each pin fails on the unfixed source for the reason its card names; the
content is synthetic, of the card's shape — no text from any real
project.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from capybase.git_backend import GitBackend
from capybase.process_hygiene import _CAPTURE_CAP_BYTES, _TRUNCATION_MARKER
from capybase.resurrection import scan_resurrections
from tests.conftest import git


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    return repo


def _commit_bytes(repo: Path, name: str, payload: bytes) -> str:
    (repo / name).write_bytes(payload)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "add " + name)
    return git(repo, "rev-parse", "HEAD^{tree}").stdout.strip()


# ---------------------------------------------------------------------------
# The raw git reader's truncation-marker refusal must be size-gated: the
# capped reader appends the marker only when it DISCARDED overflow, and it
# holds each stream at the capture cap first — so a cut stream is always
# longer than the cap. A short stream whose TEXT spells the marker is not
# a cut stream and must read as present.
# ---------------------------------------------------------------------------


def test_read_blob_answers_blob_whose_text_spells_the_marker(tmp_path):
    """A blob containing the truncation-marker bytes reads as present.

    Red on the unfixed source: _run_raw scans every output for the
    marker whatever its size, so read_blob answers None ("absent or
    unreadable") for a file the tree holds."""
    repo = _init_repo(tmp_path)
    marker = _TRUNCATION_MARKER.encode()
    body = (
        b"# synthetic module: documents the harness's own capture law\n"
        b"MARKER_DOC = 'appends " + marker + b"42 bytes discarded ...]'\n"
    )
    assert _TRUNCATION_MARKER.encode() in body
    tree = _commit_bytes(repo, "marker_doc.py", body)
    gb = GitBackend(repo)
    assert gb.read_blob(tree, "marker_doc.py") == body


def test_read_blob_still_refuses_a_really_cut_stream(tmp_path, monkeypatch):
    """Past the cap the refusal stands: a stream the capped reader cut
    (overflow discarded, marker appended) must not parse as whole."""
    repo = _init_repo(tmp_path)
    body = (b"x = 1\n" * 40)  # 240 bytes, no marker in the content
    tree = _commit_bytes(repo, "big.py", body)
    monkeypatch.setattr("capybase.process_hygiene._CAPTURE_CAP_BYTES", 64)
    gb = GitBackend(repo)
    assert gb.read_blob(tree, "big.py") is None


# ---------------------------------------------------------------------------
# The resurrection scan must decline a path whose side read FAILED: a None
# from _blob_text means the path is absent (a deletion the side expressed —
# a value the scan may mine) OR the read failed. When the side tree still
# names the path, the read failed, and mining it as the side's honest empty
# value fabricates a deletion nobody expressed.
# ---------------------------------------------------------------------------


def _build_side_edit_repo(repo: Path) -> dict:
    """base -> onto edits one line and deletes NOTHING; result adds an
    unrelated file on top, so the result's app.py matches the side's while
    its oid differs (the poison must hit the SIDE read alone — base and
    result read fine, the card's arm)."""
    body_v1 = (
        "def alpha():\n    return 1\n\n"
        "def beta():\n    return 2\n\n"
        "def gamma():\n    return 3\n\n"
        "version = 1\n"
    )
    body_v2 = body_v1.replace("version = 1", "version = 2")
    (repo / "app.py").write_text(body_v1)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base: three functions")
    base_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "app.py").write_text(body_v2)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "onto: edit one line, delete nothing")
    onto_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    (repo / "notes.txt").write_text("unrelated result-side work\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "result: unrelated file added")
    result_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    return {"base_oid": base_oid, "onto_oid": onto_oid,
            "result_oid": result_oid}


def test_scan_declines_a_path_whose_side_read_failed(tmp_path, monkeypatch):
    """A failed side read is not the side's honest empty value.

    Red on the unfixed source: with blob_at answering None for the side
    revision ALONE, the scan mines the empty side as 'the side deleted
    everything' — every base block becomes a removed region, and the
    blocks the result still carries come back flagged with stability
    'unknown' (history_depth=0: the walk that would filter them cannot
    run). blob_in_tree confirms the side tree still names the path, so
    the scan must decline it and answer no findings."""
    repo = _init_repo(tmp_path)
    oids = _build_side_edit_repo(repo)
    g = GitBackend(repo)
    assert [f.path for f in scan_resurrections(
        g, base_oid=oids["base_oid"], onto_oid=oids["onto_oid"],
        result_oid=oids["result_oid"], history_depth=0)] == []

    real_blob_at = GitBackend.blob_at

    def poisoned(self, rev, path):
        if rev == oids["onto_oid"]:
            return None  # the failed `git show side:path`
        return real_blob_at(self, rev, path)

    monkeypatch.setattr(GitBackend, "blob_at", poisoned)
    assert [f.path for f in scan_resurrections(
        g, base_oid=oids["base_oid"], onto_oid=oids["onto_oid"],
        result_oid=oids["result_oid"], history_depth=0)] == []
