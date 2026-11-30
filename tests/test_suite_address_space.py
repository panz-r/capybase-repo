"""The registered suite runs under its own address-space ceiling.

A multi-case run puts each case in a child process under a 16 GiB RLIMIT_AS
ceiling, so that a runaway in the session dies inside that child. The suite
the harness runs afterwards inherited the ceiling only because it is spawned
from the child. A suite can map far more address space than it ever occupies:
the duckdb unittest reserves more than 16 GiB of allocator arenas on a small
resident set, and under the session's ceiling it failed on a mapping it never
touches.

The case child now carries the suite's ceiling as its hard limit, and the
suite process raises its soft limit to the hard one before it runs. The
session and its builds stay under the session's ceiling. By default the suite
has no ceiling of its own: it runs as it does in a single-case run, where
nothing isolates, and what bounds its memory is the limit the run itself is
given. CAPYBASE_SUITE_AS_LIMIT bounds it at a size.

The limits are set in short-lived subprocesses: a hard limit cannot be raised
again, and the test process must not cap itself.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HARNESS = REPO / "scripts" / "live_eval_realworld.py"
M = 1024 ** 2
G = 1024 ** 3

_CEILING_DRIVER = r"""
import importlib.util, resource, sys
spec = importlib.util.spec_from_file_location("lerw_ceiling", sys.argv[1])
m = importlib.util.module_from_spec(spec)
sys.modules["lerw_ceiling"] = m
spec.loader.exec_module(m)
if len(sys.argv) > 2:
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 ** 2, int(sys.argv[2])))
m._apply_case_ceiling()
print("LIMITS", *resource.getrlimit(resource.RLIMIT_AS))
"""

_SUITE_DRIVER = r"""
import resource, sys
from capybase.verification import _run_shell_tree
lift = sys.argv[1] == "lift"
soft, size = int(sys.argv[2]), int(sys.argv[4])
hard = int(sys.argv[3])            # -1: no hard limit (the driver's own)
resource.setrlimit(resource.RLIMIT_AS, (soft, hard))
cmd = ("{python} -c \"import mmap; mmap.mmap(-1, {size}); print('mapped')\""
       ).format(python=sys.executable, size=size)
p = _run_shell_tree(cmd, cwd=".", timeout=120, lift_as_limit=lift)
out = p.stdout + p.stderr
if isinstance(out, bytes):
    out = out.decode(errors="replace")
print("RC", p.returncode)
print("OUT", out.strip()[-300:].replace("\n", " | "))
"""


def _run(code: str, *args: str, env: dict | None = None) -> str:
    """Run ``code`` in a fresh interpreter of this environment: a clean
    CAPYBASE_* slate plus the knobs the test names."""
    clean = {k: v for k, v in os.environ.items() if not k.startswith("CAPYBASE_")}
    p = subprocess.run([sys.executable, "-c", code, *args], cwd=REPO,
                       capture_output=True, text=True, timeout=300,
                       env={**clean, **(env or {})}, stdin=subprocess.DEVNULL)
    assert p.returncode == 0, f"driver failed rc={p.returncode}: {p.stderr[-600:]}"
    return p.stdout


def _line(out: str, tag: str) -> str:
    (found,) = [ln for ln in out.splitlines() if ln.startswith(tag + " ")]
    return found[len(tag) + 1:]


def _load(name: str, env: dict | None = None, argv: list[str] | None = None):
    """The harness as a module, as its tests load it."""
    import contextlib
    import io
    saved = {k: v for k, v in os.environ.items() if k.startswith("CAPYBASE_")}
    for k in list(saved):
        del os.environ[k]
    os.environ.update(env or {})
    saved_argv = sys.argv
    sys.argv = ["live_eval_realworld.py", *(argv or [])]
    spec = importlib.util.spec_from_file_location(name, HARNESS)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            spec.loader.exec_module(m)
    finally:
        sys.modules.pop(name, None)
        sys.argv = saved_argv
        for k in [k for k in os.environ if k.startswith("CAPYBASE_")]:
            del os.environ[k]
        os.environ.update(saved)
    return m


def test_the_default_ceilings():
    """The session keeps the 16G ceiling it had; the suite has none of its
    own (0): it runs as it does in a single-case run."""
    m = _load("lerw_suite_default")
    assert m._CASE_AS_LIMIT == 16 * G
    assert m._SUITE_AS_LIMIT == 0


def test_the_suite_ceiling_reads_its_knob():
    """CAPYBASE_SUITE_AS_LIMIT takes a K/M/G/T suffix like the session's;
    garbage reads the default without a crash."""
    assert _load("lerw_suite_2g", {"CAPYBASE_SUITE_AS_LIMIT": "2G"})._SUITE_AS_LIMIT == 2 * G
    assert _load("lerw_suite_junk", {"CAPYBASE_SUITE_AS_LIMIT": "junk"})._SUITE_AS_LIMIT == 0


def test_the_case_child_keeps_the_suite_room_above_the_session():
    """In the child: the soft limit is the session's ceiling, the hard
    limit the suite's."""
    out = _run(_CEILING_DRIVER, str(HARNESS),
               env={"CAPYBASE_CASE_AS_LIMIT": "192M", "CAPYBASE_SUITE_AS_LIMIT": "640M"})
    assert _line(out, "LIMITS") == f"{192 * M} {640 * M}"


def test_the_parents_hard_limit_bounds_the_suite_room():
    """A hard limit the parent runs under cannot be raised: the suite's
    room ends there, never below the session's ceiling."""
    out = _run(_CEILING_DRIVER, str(HARNESS), str(2 * G),
               env={"CAPYBASE_CASE_AS_LIMIT": "512M"})
    assert _line(out, "LIMITS") == f"{512 * M} {2 * G}"


def test_a_suite_ceiling_below_the_session_is_never_a_lower_hard_limit():
    """A suite ceiling set under the session's ceiling would make a hard
    limit the session's soft limit could not sit under: the ceiling
    itself is the hard limit then."""
    out = _run(_CEILING_DRIVER, str(HARNESS),
               env={"CAPYBASE_CASE_AS_LIMIT": "192M", "CAPYBASE_SUITE_AS_LIMIT": "64M"})
    assert _line(out, "LIMITS") == f"{192 * M} {192 * M}"


def test_by_default_the_suite_has_no_ceiling_of_its_own():
    """No size given: the hard limit is removed, so that the suite can be
    lifted to none. The session's ceiling is the soft limit, as before."""
    out = _run(_CEILING_DRIVER, str(HARNESS), env={"CAPYBASE_CASE_AS_LIMIT": "192M"})
    assert _line(out, "LIMITS") == f"{192 * M} -1"      # -1: no hard limit
    out = _run(_CEILING_DRIVER, str(HARNESS),
               env={"CAPYBASE_CASE_AS_LIMIT": "192M", "CAPYBASE_SUITE_AS_LIMIT": "0"})
    assert _line(out, "LIMITS") == f"{192 * M} -1"


def test_the_lifted_suite_runs_with_no_ceiling():
    """A 500 MiB mapping that is never touched: refused under the
    session's 256 MiB ceiling, mapped once the suite is lifted to a hard
    limit that is none. Nothing is resident: the limit is on the map."""
    out = _run(_SUITE_DRIVER, "lift", str(256 * M), "-1", str(500 * M))
    assert _line(out, "RC") == "0"
    assert _line(out, "OUT").endswith("mapped")
    out = _run(_SUITE_DRIVER, "stay", str(256 * M), "-1", str(500 * M))
    assert _line(out, "RC") != "0"
    assert "Cannot allocate memory" in _line(out, "OUT")


def test_the_suite_maps_past_the_session_ceiling_once_lifted():
    """A mapping of 500 MiB that is never touched: under the session's
    256 MiB ceiling it is refused; with the lift, up to the 1024 MiB hard
    limit, it succeeds. Nothing is resident: the limit is on the map."""
    out = _run(_SUITE_DRIVER, "lift", str(256 * M), str(1024 * M), str(500 * M))
    assert _line(out, "RC") == "0"
    assert _line(out, "OUT").endswith("mapped")


def test_without_the_lift_the_session_ceiling_holds():
    """The same command, not lifted: the mapping is refused — the ceiling
    still does its work for the session's own processes."""
    out = _run(_SUITE_DRIVER, "stay", str(256 * M), str(1024 * M), str(500 * M))
    assert _line(out, "RC") != "0"
    assert "Cannot allocate memory" in _line(out, "OUT")   # mmap's ENOMEM


def test_the_lift_is_nothing_where_the_limits_are_equal():
    """No ceiling above the soft limit (a single-case run, an uncapped
    child): the limits are left as they are, and a map that fits works."""
    out = _run(_SUITE_DRIVER, "lift", str(1024 * M), str(1024 * M), str(500 * M))
    assert _line(out, "RC") == "0"
    assert _line(out, "OUT").endswith("mapped")


def test_only_the_registered_suite_is_lifted():
    """WIRING: the suite run asks for the lift; no other spawn does, so
    the session and its builds keep the session's ceiling."""
    import inspect

    m = _load("lerw_suite_wiring")
    assert "lift_as_limit=True" in inspect.getsource(m._run_registered_tests)
    assert HARNESS.read_text().count("lift_as_limit=True") == 1
