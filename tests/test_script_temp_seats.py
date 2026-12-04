"""A script's temporary files and directories go to disk-backed scratch.

/tmp on this box is a tmpfs: every byte in it is RAM. The package's own
temp seats go through ``scratch_dir()``; thirteen seats in eight scripts
still took tempfile's default, so a script run directly put its
worktrees and clones in tmpfs, the shape the OOM law was written for.
The scripts that import the package lazily import ``scratch_dir`` at the
seat; the others at module scope.

The pin is open over scripts/: a bare temp call in any script fails it.
"""

from __future__ import annotations

import ast
from pathlib import Path

from capybase.process_hygiene import scratch_dir

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"

#: tempfile's calls that take a directory.
TEMP_CALLS = {"mkdtemp", "TemporaryDirectory", "NamedTemporaryFile", "mkstemp"}


def _bare_temp_seats() -> dict[str, list[int]]:
    out: dict[str, list[int]] = {}
    for path in sorted(SCRIPTS.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr in TEMP_CALLS
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id == "tempfile"):
                continue
            if not any(kw.arg == "dir" for kw in node.keywords):
                out.setdefault(str(path.relative_to(SCRIPTS)), []).append(
                    node.lineno)
    return out


def test_no_script_takes_tempfiles_default_directory():
    bare = _bare_temp_seats()
    assert not bare, (
        f"tempfile called without dir=, so under the tmpfs /tmp: {bare}; "
        f"pass dir=scratch_dir() from capybase.process_hygiene")


def test_scratch_dir_is_not_the_tmpfs_default(tmp_path, monkeypatch):
    """The helper's own contract, since the seats now ride it: a configured
    root wins, and an unset one is the worktree root, never /tmp."""
    from capybase import process_hygiene
    assert scratch_dir(str(tmp_path)) == str(tmp_path)
    monkeypatch.delenv("TMPDIR", raising=False)
    root = process_hygiene.worktree_root()
    assert scratch_dir() == root
    assert not root.startswith(("/tmp", "/dev/shm")), root
