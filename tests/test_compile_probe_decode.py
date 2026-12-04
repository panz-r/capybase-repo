"""The Python and Rust compile probes read output that is not UTF-8.

Both probes ran their compiler with ``text=True`` and no error handler,
so ``subprocess.run`` decoded the output strictly. A byte the compiler
echoed that was not UTF-8 — a source line or a path carried raw — raised
UnicodeDecodeError out of the probe itself. A probe maps exactly one
outcome to undecidable (the timeout) and otherwise hands the caller the
compiler's answer; this one escaped with neither, and the validator
behind it lost its reading. The gcc probe decodes with
``errors="replace"`` for this reason; these two do the same.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

from capybase import verification


def _fake_tool(directory: Path, name: str, body: str) -> Path:
    """A stand-in compiler: a shell script that prints what the test
    wants and exits as the test says."""
    tool = directory / name
    tool.write_text(f"#!/bin/sh\n{body}\n")
    tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    return tool


def test_the_rust_probe_reads_output_that_is_not_utf8(tmp_path):
    # rustc echoes a source line raw; \377 is a byte in every shell
    rustc = _fake_tool(
        tmp_path, "rustc",
        "printf 'warning: raw \\377\\376 line\\n' >&2\nexit 0\n")
    answer = verification._rustc_metadata_compile(
        "pub fn f() {}\n", rustc_path=str(rustc))
    assert answer == (True, ["warning: raw \ufffd\ufffd line"])


def test_the_python_probe_reads_output_that_is_not_utf8(tmp_path,
                                                        monkeypatch):
    python3 = _fake_tool(
        tmp_path, "python3",
        "printf 'SyntaxError: raw \\377\\376 byte\\n' >&2\nexit 1\n")
    monkeypatch.setenv(
        "PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    assert verification._compile_python("x = (\n") == \
        (False, "SyntaxError: raw \ufffd\ufffd byte")
