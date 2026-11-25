"""The Tcl config the harness hands to sqlite's build is the real one
(2026-11-25).

The Tcl dev tree the harness extracts from Debian packages holds two
``tclConfig.sh`` files: a two-line wrapper and the real configuration
beside it. The wrapper only sources the real one through a system path.
sqlite's ``tool/buildtclext.tcl`` reads the stub library's flags from the
file's own text, so handed the wrapper it stops with "can't read
LIBSTUB", and sqlite's suite cannot run. The helper that finds the file
returned whichever one a directory walk met first.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(REPO))
import corpus._realworld_build as _B  # noqa: E402


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load("live_eval_realworld_tcl", "scripts/live_eval_realworld.py")

WRAPPER = "#! /bin/sh\n. /usr/lib/`dpkg-architecture -qDEB_HOST_MULTIARCH`/tcl8.6/tclConfig.sh\n"
REAL = "TCL_VERSION='8.6'\nTCL_STUB_LIB_SPEC='-L/x/y -ltclstub8.6'\n"


def _prefix(tmp_path: Path, files: dict) -> Path:
    root = tmp_path / "includes"
    for rel, text in files.items():
        p = root / "tcl-lib" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return root


def _config_under(monkeypatch, root: Path) -> str:
    monkeypatch.setattr(_B, "DATASET_INCLUDE_PREFIX", root)
    return _M._tcl_config_sh()


def test_the_real_config_is_chosen_over_the_wrapper(monkeypatch, tmp_path):
    # the wrapper sorts first: a plain "first hit" would return it
    root = _prefix(tmp_path, {"usr/lib/tcl8.6/tclConfig.sh": WRAPPER,
                              "usr/lib/x86_64-linux-gnu/tcl8.6/tclConfig.sh": REAL})
    got = _config_under(monkeypatch, root)
    assert got == str(root / "tcl-lib/usr/lib/x86_64-linux-gnu/tcl8.6/tclConfig.sh")


@pytest.mark.parametrize("only", [WRAPPER, REAL])
def test_the_only_config_present_is_returned(monkeypatch, tmp_path, only):
    root = _prefix(tmp_path, {"usr/lib/tcl8.6/tclConfig.sh": only})
    assert _config_under(monkeypatch, root) == str(
        root / "tcl-lib/usr/lib/tcl8.6/tclConfig.sh")


def test_no_extracted_tree_names_no_config(monkeypatch, tmp_path):
    assert _config_under(monkeypatch, tmp_path / "absent") == ""


def test_the_choice_does_not_depend_on_the_walk_order(monkeypatch, tmp_path):
    root = _prefix(tmp_path, {"a/tclConfig.sh": REAL.replace("/x/y", "/a"),
                              "b/tclConfig.sh": REAL})
    first = _config_under(monkeypatch, root)
    assert _config_under(monkeypatch, root) == first
    assert first.endswith("a/tclConfig.sh")

