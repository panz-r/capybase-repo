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
