"""TRIAL-R79 followup 1 — the nlohmann era-conditional flag.

nlohmann-0055's forensics: the pre-continue build died on
test/thirdparty/catch/catch.hpp's altStackMem — the EXACT era error
Sprint-26 A3's -DJSON_BuildTests=OFF exists to suppress — because
sha 8d88a1da's CMakeLists names the option ``BuildTests`` (line 8);
the modern name postdates the era, and CMake SILENTLY IGNORES
unknown -D variables, so the deep-history tree built the tests
anyway. The prepare now carries BOTH names (the unknown one is
ignored per era — CMake's own documented contract).

Pins (parent-RED both): the table entry carries both option names,
and the ERA BEHAVIOR is proven on a real producer — a fixture
CMakeLists that knows only the OLD name (the 0055 shape) configures
with tests OFF under the actual prepare command (the failing test
target is absent from the generated build).
"""
import subprocess
import shutil
from pathlib import Path

from corpus._realworld_build import C_PREPARE_COMMANDS

ENTRY = C_PREPARE_COMMANDS["nlohmann-json-history"]


def test_the_entry_carries_both_era_names():
    """JSON_BuildTests (modern) AND BuildTests (the deep-history
    name) — parent-RED: only the modern name rode."""
    assert "-DJSON_BuildTests=OFF" in ENTRY
    assert "-DBuildTests=OFF" in ENTRY


def test_the_old_name_era_actually_disables_tests(tmp_path):
    """THE PRODUCER PIN: a CMakeLists that knows only BuildTests
    (sha 8d88a1da's shape) — the real prepare command leaves the
    test target OUT of the build. Parent-RED: with only the modern
    name, the test target rides and the failing test file breaks
    the build."""
    if not shutil.which("cmake"):
        import pytest
        pytest.skip("cmake absent")
    src = tmp_path / "src"
    src.mkdir()
    (src / "CMakeLists.txt").write_text(
        'cmake_minimum_required(VERSION 3.5)\n'
        "project(era_probe CXX)\n"
        'option(BuildTests "Build the unit tests" ON)\n'
        "add_library(core STATIC main.cpp)\n"
        "if (BuildTests)\n"
        "  add_subdirectory(test)\n"
        "endif()\n")
    (src / "main.cpp").write_text("int core() { return 0; }\n")
    test = src / "test"
    test.mkdir()
    (test / "CMakeLists.txt").write_text(
        "add_executable(unit unit.cpp)\n")
    # the era-error stand-in: a test TU that cannot compile
    (test / "unit.cpp").write_text(
        "enum { N = 4 * (1 << 30) }; char arr[N]; int main(){}\n")
    import shlex
    r = subprocess.run(shlex.split(ENTRY), cwd=src, capture_output=True,
                       text=True, timeout=180)
    assert r.returncode == 0, r.stderr[-400:]
    # the test subdirectory must NOT have entered the build
    assert not (src / "build" / "test").exists(), \
        "the old-name era built the tests anyway"
