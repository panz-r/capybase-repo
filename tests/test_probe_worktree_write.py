"""A probe's swap and restore take the backend's write, and a restore
that fails is said.

A whole-file probe (cargo, clippy, the C build, the shadow tests) puts
the buffer on disk at its real path, runs the tool, and puts the
pre-check bytes back. Both writes were in place: on a full disk the
write-open truncated the worktree file before it failed, and the restore
then rewrote it on the same full disk — and a restore that raised from
the ``finally`` replaced the exception the body was already leaving,
with nothing in the journal naming the file that was left behind.

The backend's write is tmp + ``os.replace``: a failed one leaves the
file as it was. A failed restore is journaled with its path, and the
body's own exception is the one that leaves.
"""
from __future__ import annotations

import pathlib

import pytest

from capybase import git_backend, verification
from capybase.config import ValidationConfig
from capybase.verification import (
    BuildStateTracker, VerificationEngine, temp_worktree_file)

_BEFORE = b"int before;\n"
_AFTER = "int after;\n"


def _fail_replace(monkeypatch, failing_call: int) -> list[str]:
    """Let every ``os.replace`` through but the ``failing_call``-th
    (counting from 1), which fails as a full disk does. Returns the
    list of destinations the calls were headed for."""
    real = git_backend.os.replace
    destinations: list[str] = []

    def _replace(src, dst):
        destinations.append(str(dst))
        if len(destinations) == failing_call:
            raise OSError(28, "No space left on device")
        return real(src, dst)

    monkeypatch.setattr(git_backend.os, "replace", _replace)
    return destinations


def _recorder() -> tuple[list[tuple[str, dict]], object]:
    events: list[tuple[str, dict]] = []
    return events, (lambda event, payload: events.append((event, dict(payload))))


def test_a_failed_swap_leaves_the_file_as_it_was(tmp_path, monkeypatch):
    """The swap does not open the file for writing: a replace that
    fails leaves the saved bytes under the name and no tmp beside it."""
    target = tmp_path / "a.c"
    target.write_bytes(_BEFORE)
    _fail_replace(monkeypatch, 1)

    with pytest.raises(OSError, match="No space left"):
        with temp_worktree_file(str(tmp_path), "a.c", _AFTER):
            pass

    assert target.read_bytes() == _BEFORE
    # the conftest parks the config dir beside it; only the file and
    # a tmp of its own are the probe's to answer for
    assert [p.name for p in tmp_path.iterdir()
            if p.name.startswith("a.c")] == ["a.c"]


def test_the_restore_takes_the_same_write(tmp_path, monkeypatch):
    """A clean body, a restore whose replace fails: the body's result is
    what it was, and the file is still the probed text — said, and
    raised, because nothing else is leaving."""
    target = tmp_path / "a.c"
    target.write_bytes(_BEFORE)
    destinations = _fail_replace(monkeypatch, 2)
    events, journal = _recorder()

    with pytest.raises(OSError, match="No space left"):
        with temp_worktree_file(str(tmp_path), "a.c", _AFTER, journal=journal):
            assert target.read_bytes() == _AFTER.encode()

    assert len(destinations) == 2
    assert target.read_bytes() == _AFTER.encode()
    assert [e[0] for e in events] == ["verify_probe_restore_failed"]
    assert events[0][1]["path"] == "a.c"
    assert "No space left on device" in events[0][1]["error"]
    # the conftest parks the config dir beside it; only the file and
    # a tmp of its own are the probe's to answer for
    assert [p.name for p in tmp_path.iterdir()
            if p.name.startswith("a.c")] == ["a.c"]


def test_a_failed_restore_never_replaces_the_body_s_exception(
        tmp_path, monkeypatch):
    """The body raised, and the restore failed too: the body's exception
    is the one that leaves, and the journal carries the restore's."""
    target = tmp_path / "a.c"
    target.write_bytes(_BEFORE)
    _fail_replace(monkeypatch, 2)
    events, journal = _recorder()

    with pytest.raises(RuntimeError, match="the tool died"):
        with temp_worktree_file(str(tmp_path), "a.c", _AFTER, journal=journal):
            raise RuntimeError("the tool died")

    assert target.read_bytes() == _AFTER.encode()
    assert [e[0] for e in events] == ["verify_probe_restore_failed"]
    assert events[0][1]["path"] == "a.c"


def test_a_clean_round_trip_says_nothing(tmp_path, monkeypatch):
    """The uninterrupted write: the bytes go back whole, the journal is
    silent, and no tmp is left beside the file."""
    target = tmp_path / "a.c"
    target.write_bytes(_BEFORE)
    events, journal = _recorder()

    with temp_worktree_file(str(tmp_path), "a.c", _AFTER, journal=journal):
        assert target.read_bytes() == _AFTER.encode()

    assert target.read_bytes() == _BEFORE
    assert events == []
    # the conftest parks the config dir beside it; only the file and
    # a tmp of its own are the probe's to answer for
    assert [p.name for p in tmp_path.iterdir()
            if p.name.startswith("a.c")] == ["a.c"]


_SRC = "int main(void) { return 0; }\n"


def _engine() -> VerificationEngine:
    return VerificationEngine.default(ValidationConfig(
        cc_build_command="true", enable_syntax_preflight=False))


def test_the_c_build_branch_writes_no_file_in_place(tmp_path, monkeypatch):
    """The C build's branch swaps the buffer in and the saved bytes back
    without one in-place write: every file it lays down goes through
    the backend's write."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.c").write_bytes(_BEFORE)
    destinations = []
    real_replace = git_backend.os.replace
    monkeypatch.setattr(git_backend.os, "replace",
                        lambda s, d: (destinations.append(str(d)),
                                      real_replace(s, d))[1])

    def _no_in_place(self, data):
        raise AssertionError(f"in-place write at {self}")

    monkeypatch.setattr(pathlib.Path, "write_bytes", _no_in_place)
    eng = _engine()

    r = eng.verify_file("src/main.c", "c", _SRC, [], repo_root=str(tmp_path),
                        whole_text=_SRC)

    assert r.features.get("syntax_tool") == "cc_build_command"
    assert (tmp_path / "src" / "main.c").read_bytes() == _BEFORE
    assert len(destinations) == 2, destinations
    assert [p.name for p in (tmp_path / "src").iterdir()] == ["main.c"]


def test_the_c_build_branch_says_a_failed_restore_and_keeps_the_body_s_exception(
        tmp_path, monkeypatch):
    """The branch's own restore, on a raise the branch does not handle:
    the raise leaves as itself, and the journal names the file left
    holding the buffer."""
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.c").write_bytes(_BEFORE)
    _fail_replace(monkeypatch, 2)
    events, sink = _recorder()
    eng = _engine()
    eng.build_state = BuildStateTracker(event_sink=sink)

    def _dies(*_a, **_k):
        raise RuntimeError("the tool died")

    monkeypatch.setattr(verification, "_run_shell_tree", _dies)

    with pytest.raises(RuntimeError, match="the tool died"):
        eng.verify_file("src/main.c", "c", _SRC, [], repo_root=str(tmp_path),
                        whole_text=_SRC)

    assert (tmp_path / "src" / "main.c").read_bytes() == _SRC.encode()
    assert [e[0] for e in events] == ["verify_probe_restore_failed"]
    assert events[0][1]["path"] == "src/main.c"


# --- the Rust runner's cargo check: its own swap and restore ---------------

_CARGO_SRC = "fn probed() {}\n"


def _crate(tmp_path):
    root = tmp_path / "crate"
    (root / "src").mkdir(parents=True)
    (root / "Cargo.toml").write_text("[package]\nname = 'x'\n")
    return root


def _cargo_stand_in(monkeypatch, run=None):
    """cargo a stand-in that passes and prints nothing, or ``run``."""
    from capybase.adapters import lsp

    class _Proc:
        returncode = 0
        stdout = ""
        stderr = ""

    monkeypatch.setattr(lsp, "_resolve", lambda p: "/usr/bin/cargo")
    monkeypatch.setattr(lsp, "_run_bounded",
                        run or (lambda argv, **k: (_Proc(), False)))


def test_the_cargo_probe_writes_no_file_in_place(tmp_path, monkeypatch):
    """The cargo check swaps the buffer into the module's place and the
    saved bytes back without one in-place write."""
    from capybase.adapters import lsp
    _cargo_stand_in(monkeypatch)
    root = _crate(tmp_path)
    module = root / "src" / "lib.rs"
    module.write_bytes(_BEFORE)

    def _no_in_place(self, data, *a, **k):
        raise AssertionError(f"in-place write at {self}")

    monkeypatch.setattr(pathlib.Path, "write_text", _no_in_place)
    monkeypatch.setattr(pathlib.Path, "write_bytes", _no_in_place)
    d = lsp.RustAnalyzerRunner()._check_cargo(_CARGO_SRC, "src/lib.rs", str(root))
    assert d.checked
    assert module.read_bytes() == _BEFORE
    assert [p.name for p in module.parent.iterdir()] == ["lib.rs"]


def test_the_cargo_probe_leaves_a_symlinked_module_a_link(tmp_path, monkeypatch):
    """A module that is a link stays a link: the link is set aside for the
    swap and re-created after, and what it points at is never written."""
    from capybase.adapters import lsp
    _cargo_stand_in(monkeypatch)
    root = _crate(tmp_path)
    pointed = root / "real.rs"
    pointed.write_text("fn real() {}\n")
    (root / "src" / "lib.rs").symlink_to(pointed)
    d = lsp.RustAnalyzerRunner()._check_cargo(_CARGO_SRC, "src/lib.rs", str(root))
    assert d.checked
    assert (root / "src" / "lib.rs").is_symlink()
    assert pointed.read_text() == "fn real() {}\n"


def test_the_cargo_probe_says_a_failed_restore(tmp_path, monkeypatch):
    """A clean probe, a restore whose replace fails: the failure is said
    with its path and raises, as nothing else is leaving."""
    from capybase.adapters import lsp
    _cargo_stand_in(monkeypatch)
    root = _crate(tmp_path)
    (root / "src" / "lib.rs").write_bytes(_BEFORE)
    _fail_replace(monkeypatch, 2)
    events, sink = _recorder()

    with pytest.raises(OSError, match="No space left"):
        lsp.RustAnalyzerRunner(journal=sink)._check_cargo(
            _CARGO_SRC, "src/lib.rs", str(root))

    assert [e[0] for e in events] == ["verify_probe_restore_failed"]
    assert events[0][1]["path"] == "src/lib.rs"
    assert (root / "src" / "lib.rs").read_text() == _CARGO_SRC


def test_the_cargo_probe_keeps_its_abstention_when_the_restore_fails_too(
        tmp_path, monkeypatch):
    """The probe's belt abstains on an error; a restore that fails after
    it is said and does not replace the abstention with its own error."""
    from capybase.adapters import lsp
    _cargo_stand_in(monkeypatch)
    root = _crate(tmp_path)
    (root / "src" / "lib.rs").write_bytes(_BEFORE)

    def _dies(argv, **k):
        raise OSError("cargo vanished")

    monkeypatch.setattr(lsp, "_run_bounded", _dies)
    _fail_replace(monkeypatch, 2)
    events, sink = _recorder()
    d = lsp.RustAnalyzerRunner(journal=sink)._check_cargo(
        _CARGO_SRC, "src/lib.rs", str(root))
    assert d.checked is False
    assert [e[0] for e in events] == ["verify_probe_restore_failed"]
