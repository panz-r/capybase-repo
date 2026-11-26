"""The harness's era headers are not kept on /tmp, and a tree that is not
whole is extracted again (2026-11-26).

/tmp on the machine the trials run on is a tmpfs: every byte of it is
memory. The trial program extracted the Tcl dev tree there at startup and
every sqlite case that needs ``tcl.h`` read it from there. /var/tmp is not
its place either: systemd deletes every file there that was not read for 30
days, one at a time, and the cargo cache was damaged that way. The tree is a
cache. It lives under the user's cache directory, and the extractor checks
that it is whole instead of trusting a directory that exists.
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(REPO))
import corpus._realworld_build as _B  # noqa: E402


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


_M = _load("live_eval_realworld_era_includes", "scripts/live_eval_realworld.py")

WRAPPER = ("#! /bin/sh\n. /usr/lib/`dpkg-architecture -qDEB_HOST_MULTIARCH`"
           "/tcl8.6/tclConfig.sh\n")
FRESH_CONFIG = (
    "TCL_INCLUDE_SPEC='-I/usr/include/tcl8.6'\n"
    "TCL_LIB_SPEC='-L/usr/lib/x86_64-linux-gnu -ltcl8.6'\n"
    "TCL_STUB_LIB_SPEC='-L/usr/lib/x86_64-linux-gnu -ltclstub8.6'\n")
REAL_IN_LIB = "usr/lib/x86_64-linux-gnu/tcl8.6/tclConfig.sh"
REAL_REL = f"tcl-lib/{REAL_IN_LIB}"


def _write(path: Path, text) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _package(dest: Path) -> None:
    """What ``dpkg-deb -x`` writes out of the package, under ``dest``."""
    _write(dest / "usr/include/tcl8.6/tcl.h", "#ifndef _TCL\n")
    _write(dest / "usr/lib/x86_64-linux-gnu/libtclstub8.6.a", "!<arch>\n")
    _write(dest / REAL_IN_LIB, FRESH_CONFIG)
    _write(dest / "usr/lib/tcl8.6/tclConfig.sh", WRAPPER)


def _tree_at(prefix: Path, *, config: str = FRESH_CONFIG) -> None:
    """What an extraction leaves under a prefix, short of the retargeting."""
    _package(prefix / "tcl-lib")
    shutil.copytree(prefix / "tcl-lib/usr/include/tcl8.6", prefix / "tcl8.6")
    if config != FRESH_CONFIG:
        _write(prefix / REAL_REL, config)


def _retargeted(prefix: Path) -> str:
    """The real config as the extractor leaves it under ``prefix``."""
    lib = prefix / "tcl-lib/usr/lib/x86_64-linux-gnu"
    return (f"TCL_INCLUDE_SPEC='-I{prefix / 'tcl8.6'}'\n"
            f"TCL_LIB_SPEC='-L{lib / 'tcl8.6'} -ltcl8.6'\n"
            f"TCL_STUB_LIB_SPEC='-L{lib} -ltclstub8.6'\n")


def _fake_extraction(monkeypatch, calls: list, *, download_fails: bool = False):
    """Stand in for the three commands the extractor runs, writing what the
    package holds into the places it names."""
    real = subprocess.run

    def run(cmd, **kw):
        calls.append(cmd[0])
        if cmd[0] == "apt-get":
            if download_fails:
                raise subprocess.CalledProcessError(100, cmd)
            (Path(kw["cwd"]) / "tcl8.6-dev_8.6.17_amd64.deb").write_bytes(b"")
        elif cmd[0] == "dpkg-deb":
            _package(Path(cmd[3]))
        elif cmd[0] == "cp":
            shutil.copytree(cmd[2], cmd[3])
        else:
            return real(cmd, **kw)
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr("subprocess.run", run)


def _under(monkeypatch, tmp_path: Path) -> Path:
    prefix = tmp_path / "includes"
    monkeypatch.setattr(_B, "DATASET_INCLUDE_PREFIX", prefix)
    return prefix


# --- where the tree lives ---------------------------------------------------

def test_the_tree_lives_under_the_users_cache_directory(monkeypatch, tmp_path):
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert _B.era_include_home() == tmp_path / ".cache" / "capybase-era-includes"
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    assert _B.era_include_home() == tmp_path / "xdg" / "capybase-era-includes"


def test_the_default_prefix_is_under_no_pruned_root(monkeypatch, tmp_path):
    """/tmp is memory on the trial machine, and nothing under /var/tmp or
    /tmp survives unread for a month."""
    monkeypatch.delenv("CAPYBASE_ERA_INCLUDE_PREFIX", raising=False)
    monkeypatch.delenv("XDG_CACHE_HOME", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    prefix = _B.era_include_prefix()
    parts = prefix.parts
    assert "/var/tmp" not in parts and "/tmp" not in parts
    assert prefix == tmp_path / ".cache" / "capybase-era-includes"


def test_the_environment_names_another_prefix_and_an_empty_value_names_none(
        monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "xdg"))
    monkeypatch.setenv("CAPYBASE_ERA_INCLUDE_PREFIX", str(tmp_path / "elsewhere"))
    assert _B.era_include_prefix() == tmp_path / "elsewhere"
    monkeypatch.setenv("CAPYBASE_ERA_INCLUDE_PREFIX", "")
    assert _B.era_include_prefix() == tmp_path / "xdg" / "capybase-era-includes"


def test_no_file_of_the_harness_names_the_old_place():
    for rel in ("corpus/_realworld_build.py", "scripts/live_eval_realworld.py"):
        source = (REPO / rel).read_text(encoding="utf-8")
        assert "/tmp/capybase-era-includes" not in source, rel
    # the trial program writes where the corpus module says, not to a place
    # of its own
    trial = (REPO / "scripts" / "live_eval_realworld.py").read_text(
        encoding="utf-8")
    assert "from corpus._realworld_build import DATASET_INCLUDE_PREFIX" in trial
    assert ".era-includes.ok" not in trial


# --- a whole tree is kept, any other is extracted again --------------------

def test_a_whole_tree_is_left_alone(monkeypatch, tmp_path):
    prefix = _under(monkeypatch, tmp_path)
    _tree_at(prefix, config=_retargeted(prefix))

    def refuse(*a, **kw):
        raise AssertionError("a whole tree must not be downloaded again")

    monkeypatch.setattr("subprocess.run", refuse)
    _M._ensure_dataset_includes()
    assert _M._tcl_config_sh() == str(prefix / REAL_REL)


def test_no_tree_is_extracted_and_names_its_own_prefix(monkeypatch, tmp_path):
    prefix = _under(monkeypatch, tmp_path)
    calls: list = []
    _fake_extraction(monkeypatch, calls)
    _M._ensure_dataset_includes()
    assert calls == ["apt-get", "dpkg-deb", "cp"]
    assert _M._era_includes_complete(prefix)
    real = prefix / REAL_REL
    # the package's config names the build machine's directories; the
    # extracted one names this prefix
    assert "/usr/include/tcl8.6" not in real.read_text(encoding="utf-8")
    assert f"TCL_INCLUDE_SPEC='-I{prefix / 'tcl8.6'}'" in real.read_text(
        encoding="utf-8")
    assert _M._tcl_config_sh() == str(real)
    # the include flags and the configure argument follow from it
    monkeypatch.delenv("CAPYBASE_TCL_CONFIG_SH", raising=False)
    assert _B.dataset_include_flags("sqlite-history") == (
        f"-I{prefix / 'tcl8.6'}")
    assert _B.dataset_configure_flags("sqlite-history") == ""


def test_a_tree_cut_short_is_extracted_again(monkeypatch, tmp_path):
    """A download that was interrupted left a directory with the headers
    and no stub library. It used to be trusted for as long as it existed."""
    prefix = _under(monkeypatch, tmp_path)
    _tree_at(prefix, config=_retargeted(prefix))
    (prefix / "tcl-lib/usr/lib/x86_64-linux-gnu/libtclstub8.6.a").unlink()
    # and a file of no package, left behind by whatever cut the download
    _write(prefix / "tcl8.6/leftover.h", "x\n")
    assert not _M._era_includes_complete(prefix)
    calls: list = []
    _fake_extraction(monkeypatch, calls)
    _M._ensure_dataset_includes()
    assert calls == ["apt-get", "dpkg-deb", "cp"]
    assert _M._era_includes_complete(prefix)
    assert not (prefix / "tcl8.6/leftover.h").exists()


def test_a_tree_carried_over_from_another_prefix_is_extracted_again(
        monkeypatch, tmp_path):
    """The config names the prefix it was extracted under. Moved, it would
    send the build to a directory that is gone."""
    prefix = _under(monkeypatch, tmp_path)
    _tree_at(prefix, config=_retargeted(tmp_path / "somewhere-else"))
    assert not _M._era_includes_complete(prefix)
    calls: list = []
    _fake_extraction(monkeypatch, calls)
    _M._ensure_dataset_includes()
    assert calls == ["apt-get", "dpkg-deb", "cp"]
    assert _M._tcl_config_sh() == str(prefix / REAL_REL)


def test_a_failed_download_leaves_the_next_start_free_to_try_again(
        monkeypatch, tmp_path):
    """A marker used to say, once a download had succeeded, that none would
    run again; under /tmp a reboot took it away with the tree. Nothing
    clears the cache directory, so the marker is gone and the tree alone
    decides."""
    prefix = _under(monkeypatch, tmp_path)
    calls: list = []
    _fake_extraction(monkeypatch, calls, download_fails=True)
    _M._ensure_dataset_includes()
    assert calls == ["apt-get"]
    assert not prefix.exists()
    # nothing is left beside the tree to say the download already ran
    assert [p for p in tmp_path.iterdir() if p.name.startswith(".")] == []

    calls.clear()
    _fake_extraction(monkeypatch, calls)
    _M._ensure_dataset_includes()
    assert calls == ["apt-get", "dpkg-deb", "cp"]
    assert _M._era_includes_complete(prefix)


def test_the_prefix_the_module_reads_with_is_the_one_resolved_from_the_environment():
    assert _B.DATASET_INCLUDE_PREFIX == _B.era_include_prefix()
