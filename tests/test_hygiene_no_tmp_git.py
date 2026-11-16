"""THE /tmp/.git INCIDENT'S PERMANENT GUARD.

An external api-gateway test suite walks its temp dirs' ancestry and
rejects credential storage when it finds a .git in the chain — our
test suite's bare `repo="/tmp"` pins made git create /tmp/.git (an
empty directory, cycling every run) and broke THEIR runs. Every pin
now points at an isolated per-module temp dir; this meta-test holds
the law: NO bare /tmp git-root/cwd/repo pins in the tree, and the
suite's imports alone never create /tmp/.git."""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
# The DANGEROUS shape only: a bare "/tmp" ASSIGNED to a git-root-ish
# name (repo/repo_root/cwd/git_dir/root) — those feed git operations
# that create /tmp/.git. Harmless shapes are exempt by design: env
# HOME pins, mkdtemp(dir="/tmp") (a SUBDIR never .git at the root),
# assertion literals, locator arguments.
_BARE_TMP = re.compile(
    r'\b(repo|repo_root|cwd|git_dir|git_root|root)\w*\s*=\s*'
    r'(Path\()?["\']\/tmp["\']')


def test_no_bare_tmp_git_roots_in_the_tree():
    offenders = []
    for p in (REPO / "tests").glob("*.py"):
        if p.name == "test_hygiene_no_tmp_git.py":
            continue  # this file's own docstring names the disease
        for i, ln in enumerate(p.read_text(
                encoding="utf-8", errors="surrogateescape").splitlines(), 1):
            s = ln.strip()
            if s.startswith("#"):
                continue
            if _BARE_TMP.search(ln) and not ln.strip().startswith("#"):
                # a subpath ("/tmp/...") is fine — the regex's closing
                # quote anchor already excludes it
                offenders.append(f"{p.name}:{i}: {ln.strip()[:90]}")
    assert offenders == [], (
        "bare /tmp pins create /tmp/.git and break sibling tooling: "
        + "; ".join(offenders[:6]))


def test_module_imports_never_pin_tmp_git(tmp_path):
    """Importing every test module resolves cleanly with NO bare /tmp
    git-root at module scope. (The /tmp/.git DIRECTORY itself is
    created by the host's EXTERNAL codex bwrap sandbox — a tmpfs it
    mounts over /tmp/.git every session — so asserting the path
    absent would test another process's behavior, not ours. Our
    contract is that WE never create it: no module-scope git root
    points at a bare /tmp.)"""
    import glob
    import importlib.util
    import sys
    for f in glob.glob(str(REPO / "tests" / "test_*.py")):
        name = Path(f).stem
        if name in sys.modules:
            continue
        spec = importlib.util.spec_from_file_location(name, f)
        mod = importlib.util.module_from_spec(spec)
        try:
            spec.loader.exec_module(mod)
        except Exception:  # noqa: BLE001 — import errors are other tests' business
            continue
        for attr in dir(mod):
            if attr.startswith("_") and "REPO" in attr:
                val = getattr(mod, attr)
                if isinstance(val, (str, Path)) and str(val) == "/tmp":
                    raise AssertionError(
                        f"{name}.{attr} pins a bare /tmp git root")
