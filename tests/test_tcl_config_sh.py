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


def test_the_stub_library_spec_is_retargeted_too(monkeypatch, tmp_path):
    """The extracted config names the build machine's directories. The
    header and library specs were retargeted on extraction; the stub
    library's spec, which sqlite's buildtclext.tcl links through, was not,
    and a tree extracted before that still names the system directory."""
    real_rel = "usr/lib/x86_64-linux-gnu/tcl8.6/tclConfig.sh"
    root = _prefix(tmp_path, {
        "usr/lib/tcl8.6/tclConfig.sh": WRAPPER,
        real_rel: ("TCL_INCLUDE_SPEC='-I/usr/include/tcl8.6'\n"
                   "TCL_LIB_SPEC='-L/usr/lib/x86_64-linux-gnu -ltcl8.6'\n"
                   "TCL_STUB_LIB_SPEC='-L/usr/lib/x86_64-linux-gnu -ltclstub8.6'\n"),
    })
    monkeypatch.setattr(_B, "DATASET_INCLUDE_PREFIX", root)
    real = root / "tcl-lib" / real_rel
    _M._retarget_tcl_config()
    text = real.read_text(encoding="utf-8")
    assert f"TCL_INCLUDE_SPEC='-I{root / 'tcl8.6'}'" in text
    assert (f"TCL_LIB_SPEC='-L{real.parent} -ltcl8.6'") in text
    # the stub library sits one directory above the config's own
    assert (f"TCL_STUB_LIB_SPEC='-L{real.parent.parent} -ltclstub8.6'") in text
    # no spec points at the system's own directories any more
    assert "'-L/usr/" not in text and "'-I/usr/" not in text
    # the wrapper names no path and is left as it is
    assert (root / "tcl-lib/usr/lib/tcl8.6/tclConfig.sh").read_text(
        encoding="utf-8") == WRAPPER
    # a second run changes nothing
    _M._retarget_tcl_config()
    assert real.read_text(encoding="utf-8") == text


def test_nothing_is_retargeted_without_an_extracted_tree(monkeypatch, tmp_path):
    monkeypatch.setattr(_B, "DATASET_INCLUDE_PREFIX", tmp_path / "absent")
    _M._retarget_tcl_config()


def test_a_config_left_without_its_closing_quote_is_repaired(monkeypatch,
                                                            tmp_path):
    """The first retargeting of the include spec dropped the quote that
    closed its value."""
    real_rel = "usr/lib/x86_64-linux-gnu/tcl8.6/tclConfig.sh"
    root = tmp_path / "includes"
    real = root / "tcl-lib" / real_rel
    real.parent.mkdir(parents=True)
    unquoted = (f"TCL_INCLUDE_SPEC='-I{root / 'tcl8.6'}\n"
                "TCL_LIB_SPEC='-L/a/b -ltcl8.6'\n"
                "TCL_STUB_LIB_SPEC='-L/a -ltclstub8.6'\n")
    real.write_text(unquoted, encoding="utf-8")
    monkeypatch.setattr(_B, "DATASET_INCLUDE_PREFIX", root)
    _M._retarget_tcl_config()
    assert real.read_text(encoding="utf-8") == (
        f"TCL_INCLUDE_SPEC='-I{root / 'tcl8.6'}'\n"
        "TCL_LIB_SPEC='-L/a/b -ltcl8.6'\n"
        "TCL_STUB_LIB_SPEC='-L/a -ltclstub8.6'\n")
