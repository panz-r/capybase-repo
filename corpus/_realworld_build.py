"""Authentic build harness for real-world C merge-conflict cases.

The C analog of ``tests/_realworld_cargo.py``: each real-world C case is checked
out at its resolved merge commit ``M`` (or source tip) in a **disposable git
worktree** linked to the shared (blob-filtered) clone, then the **user-supplied
build command** runs against the whole tree at that commit. This is the only
honest compile signal for real-world C conflicts: standalone ``gcc -fsyntax-
only`` can't resolve ``#include`` of project-internal headers (``server.h``,
``sqliteInt.h``), exactly the limitation standalone ``rustc`` hits on
``crate::`` paths.

**Why a generic command, not a fixed one.** C builds are non-uniform — redis
uses ``make``, sqlite uses ``./configure && make``, curl uses ``./configure &&
make`` (autotools), cmake projects use ``cmake --build``. There is no single
command the way ``cargo check`` works for every Rust crate. So the build command
is **user-supplied** (per dataset); no auto-discovery (too much build-system
variety in practice). For the corpus test runs, the per-dataset defaults live in
``C_BUILD_COMMANDS`` below; in production, the user sets ``[tests]
pre_continue``/``final`` to the command for their repo.

**Isolation model** mirrors ``_realworld_cargo.py`` exactly: the shared clone is
read-only (a linked worktree is added per case and removed in ``finally``), so
the clone's HEAD is never touched. This makes the harness interrupt-safe and
xdist-safe. The worktree shares the clone's object store, so blobs fetched
during mining are reused.

**``shell=True``** is used (C build commands chain with ``&&``, e.g.
``./configure && make``). The production ``TestRunner`` uses ``shlex.split`` /
no-shell; this corpus harness is test-only and needs shell features.

**The verdict is honest, not asserted.** A real-world merge may not build
(missing build deps, platform-specific code, pre-existing repo errors), so
callers assert only the infrastructure invariant (``ran`` — the command engaged)
and record ``compiled``/errors informatively.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

# Reuse the proven worktree-cleanup helper from the cargo harness — it's fully
# generic (prunes orphaned worktrees in the shared clone).
from corpus._realworld_cargo import cleanup_orphan_worktrees


# Per-dataset build commands for the C corpus. These are the sensible defaults
# for the test runs; the user can override per-repo. C builds are non-uniform
# (no auto-discovery — too much build-system variety). Add entries as new C
# repos enter the corpus. Empty/absent = the test skips that dataset's build
# verdict (the gcc syntax floor still runs).
C_BUILD_COMMANDS: dict[str, str] = {
    # Sprint-26 C18 (era recovery): the CC wrapper fixes BOTH the -lm
    # link order (Ubuntu --as-needed drops libm placed before objects —
    # redis-0049's oracle fails on 'undefined reference to log') and
    # gcc 15's -fno-common default (hashDictType multiple definitions in
    # redis.h). VERIFIED offline: redis-server/cli/benchmark all build.
    # S30-149: -Wno-error=incompatible-pointer-types — redis-0048's class
    # (t_set.c:116 passes long long* where the era header declares int64_t*=
    # long* on LP64; era gcc warned, gcc 14+ errors BY DEFAULT). The sprint-26
    # note recorded 0040/0047/0048 as era-honest oracle-dead; this demotion
    # restores the era compiler's semantics — VERIFIED: the aaada3f tree
    # builds rc=0 to a full redis-server with the flag, Error 1 without it.
    # 2026-11-27, -fwrapv in CC and in CFLAGS: two BITFIELD fuzz tests of the
    # suite add the least value of a signed 64-bit integer to itself and read
    # the sum as it wraps. Undefined under today's defaults, both failed on
    # the tree of redis-history-0002 ("WRAP error: i64 min + min = max,
    # should be 0") and pass with the flag. One job.
    # A tree of 2019 calls strcasecmp without naming it, as C89 let a tree
    # do; today's gcc takes that for an error in gnu99, and the flag gives
    # the era's warning back (redis-history-0022).
    "redis-history": "make -j1 CC='cc -std=gnu99 -fcommon -fwrapv -Wno-error=incompatible-pointer-types -Wno-error=implicit-function-declaration -Wl,--no-as-needed' CFLAGS='-std=gnu99 -fcommon -fwrapv -Wno-error=implicit-function-declaration' MALLOC=libc FORCE_LIBC_MALLOC=yes",
    # jsonc: the era repos build with -Werror; modern gcc emits warnings the era
    # compilers did not (unused-value etc), promoting clean-era code to build
    # failures — a false era-positive. Verified: -Wno-error builds the era clean.
    "jsonc-history": 'cmake --build build -- CFLAGS="-Wno-error"',
    "sqlite-history": "./configure && make -j4",
    "nlohmann-json-history": "cmake --build build",
    "clickhouse-history": "cmake --build build",
    # libuv-history's family is of 2011-12 to 2015-01, and no tree of it
    # has a CMakeLists.txt. This is the arm of its seventeen merges before
    # 2013-07, which carry a hand-written Makefile that takes its flags on
    # the command line: today's gcc takes the era's empty parameter lists as
    # (void) and rejects its K&R prototypes, and -std=gnu99 -fpermissive
    # reads them as the era's compilers did. VERIFIED on the tree of
    # libuv-history-0100, the oldest (2026-11-27): the library and the test
    # runner build, where the plain make stops on an implicit declaration.
    # The thirty autotools merges after them take the autotools arm
    # (C_AUTOGEN_COMMANDS, C_DATASET_CFLAGS).
    "libuv-history": "make -j1 CFLAGS='-std=gnu99 -fpermissive'",
    # libgit2 builds its library, its command-line tool and its test suite
    # from one cmake configure, with every dependency it needs inside the
    # tree. VERIFIED on its newest tree (2026-11-25): 110s at one job, a
    # peak of 319 MB, no package installed and no network.
    "libgit2-history": "cmake --build build",
}

# Build timeout. C builds at a specific commit can be slow (a full sqlite
# configure+make, a redis rebuild). Cap it so a hung build can't stall the suite
# indefinitely; aligns with the cargo harness's DEFAULT_TIMEOUT (300s) but
# allows headroom for configure steps.
DEFAULT_TIMEOUT = 600


@dataclass
class BuildVerdict:
    """The result of an authentic build at a commit.

    ``ran`` is the infrastructure invariant: did the command actually engage (vs
    being absent, the worktree failing to create, or a timeout). Callers assert
    ``ran``; ``compiled``/``errors`` are recorded informatively (a real-world
    merge may not build on this machine — missing deps, platform code — and that
    is an honest signal, not a test failure).
    """
    ran: bool = False
    compiled: bool = False
    timed_out: bool = False
    errors: list[str] = field(default_factory=list)
    tool: str = "build"
    command: str = ""
    worktree: str = ""  # set even on failure, for diagnostics

    @property
    def verdict(self) -> str:
        if self.timed_out:
            return "TIMEOUT"
        if not self.ran:
            return "DID NOT RUN"
        return "PASS" if self.compiled else f"FAIL ({len(self.errors)} error(s))"


def _git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    """Run a git command in ``repo`` (mirrors _realworld_cargo._git)."""
    return subprocess.run(
        ["git", "-C", str(Path(repo).resolve()), *args],
        capture_output=True, text=True, errors="replace",  # RR46-25
        stdin=subprocess.DEVNULL, timeout=120,
    )


def run_command_at_worktree(
    clone: Path,
    sha: str,
    command: str,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    env: dict[str, str] | None = None,
    cwd_suffix: str | None = None,
) -> BuildVerdict:
    """Run ``command`` in a disposable worktree of ``clone`` checked out at ``sha``.

    Mirrors ``cargo_check_at_worktree``'s isolation model: the clone stays
    read-only, a linked worktree is added per call and removed in ``finally``.
    The command runs via ``shell=True`` (C builds chain with ``&&``).

    Args:
        clone: the shared (blob-filtered) clone directory (read-only).
        sha: the commit to check out in the worktree (merge commit M or source
            tip).
        command: the build command (e.g. ``"make -j4"``,
            ``"./configure && make"``). Run via ``shell=True``.
        timeout: seconds before the build is killed (returns ``timed_out``).
        env: optional environment overrides (merged over ``os.environ``).
        cwd_suffix: optional subdirectory of the worktree to run in (e.g.
            ``"build"`` for out-of-tree cmake builds).

    Returns a :class:`BuildVerdict`. Assert ``verdict.ran`` (infrastructure
    invariant); record ``verdict.compiled`` honestly.
    """
    td = Path(tempfile.mkdtemp(prefix="capybase-build-worktree-"))
    wt = td / "wt"
    verdict = BuildVerdict(ran=False, command=command, worktree=str(wt))
    run_env = {**os.environ, **(env or {})}
    try:
        # Materialize an isolated checkout at sha. The clone stays on whatever
        # HEAD it was on — worktree add never moves the main worktree.
        add = _git(clone, "worktree", "add", "--quiet", "--detach", str(wt), sha)
        if add.returncode != 0:
            verdict.errors = [add.stderr.strip() or "git worktree add failed"]
            return verdict
        verdict.worktree = str(wt)
        cwd = str(wt / cwd_suffix) if cwd_suffix else str(wt)
        if cwd_suffix:
            # Create the build subdir if the caller wants an out-of-tree build
            # in a fresh worktree (the checkout won't have it).
            (wt / cwd_suffix).mkdir(parents=True, exist_ok=True)

        import signal as _signal
        try:
            _proc = subprocess.Popen(
                command, shell=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                text=True, errors="replace", stdin=subprocess.DEVNULL,
                cwd=cwd, env=run_env, start_new_session=True,
            )
            try:
                _out, _err = _proc.communicate(timeout=timeout)
            except subprocess.TimeoutExpired:
                # RR46-25: the PROCESS-GROUP kill — run()'s timeout kills
                # only the shell; orphaned make/cc children kept writing
                # while the finally's rmtree deleted the tree under them
                import os as _os
                try:
                    _os.killpg(_proc.pid, _signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                _out, _err = _proc.communicate()
                verdict.ran = True
                verdict.timed_out = True
                return verdict
        except FileNotFoundError as exc:
            # The shell or command binary is absent — the command didn't engage.
            verdict.errors = [f"command not found: {exc}"]
            return verdict

        verdict.ran = True
        verdict.compiled = _proc.returncode == 0
        # First 5 non-empty stderr lines as the error summary (C compilers and
        # make emit the actionable diagnostics on stderr). Keep it bounded so a
        # verbose build doesn't bloat the test output.
        if not verdict.compiled:
            err_lines = [
                ln for ln in (_err or "").splitlines() if ln.strip()
            ]
            verdict.errors = err_lines[:5]
        return verdict
    finally:
        # Remove the worktree (force: it may have untracked build artifacts)
        # and the temp dir holding it.
        _git(clone, "worktree", "remove", "--force", str(wt))
        shutil.rmtree(td, ignore_errors=True)


#: Tests of php-src's suite that cannot pass on the machine the trials run
#: on, each for a reason no merge can change (2026-11-25, measured on a
#: pristine tree of php-src at merge 5ee2add76b44, PHP 8.4.17-dev; its
#: conflict was a version define alone, so it is not a case of the corpus).
#: The suite registered for the family is the repository's whole PHPT suite
#: minus these.
PHP_SUITE_EXCLUDED = (
    # glibc 2.43 on this machine answers open() of an invalid multibyte
    # file name with EILSEQ; the two tests expect "No such file or
    # directory". A six-line C program shows it with no PHP involved.
    "ext/standard/tests/strings/bug68996.phpt",
    "ext/fileinfo/tests/bug68996.phpt",
    # Each needs more than 2 GB: run alone inside a 2 GB scope, each was
    # killed by it.
    "Zend/tests/bug55509.phpt",
    "ext/dom/tests/parentnode_childnode_too_long_text.phpt",
    "ext/pdo_sqlite/tests/bug81740.phpt",
    "ext/standard/tests/strings/gh15613.phpt",
    # Writes and reads a 5 GB string whenever the machine has 10 GB free.
    # Run with PHP's memory limit off it reached 9.6 GB, and the kernel's
    # OOM killer took an unrelated application down with it.
    "ext/standard/tests/file/file_get_contents_file_put_contents_5gb.phpt",
    # Fails where the intl extension is not built, as the harness
    # configures php-src: it does not skip on the missing class.
    "ext/intl/tests/gh17469.phpt",
    # Two more that do not skip on what the harness's configure leaves out
    # (2026-11-26; the runner's own diffs on a tree of php-history-0002,
    # PHP 8.5). The first names pdo alone and reads the
    # PDO::PGSQL_TRANSACTION_* constants, which need pdo_pgsql. The second
    # calls bccomp() and names no extension.
    "ext/pdo_pgsql/tests/transations_deprecations.phpt",
    "ext/bcmath/tests/GHSA-x692-q9x7-8c3f.phpt",
)


def _php_suite_command() -> str:
    """php-src's PHPT suite, one test at a time, minus PHP_SUITE_EXCLUDED.

    The repository's ``make test`` runs the suite with PHP's memory limit
    off, which is right on a CI runner. Here one test grew to 9.6 GB that
    way. So the registered command runs one test at a time, tests on the
    runner's own default memory limit (128M; a test that needs more
    declares it), and the runner on 1G, which buffers one test's 128MB of
    output.

    One test at a time is the runner's switch to pass, not its default:
    since PHP 7.4 run-tests.php starts one worker per CPU unless it is
    told otherwise, and the command below relied on a default it did not
    have (about ten test processes ran at once). The switch is passed
    where the runner's help lists an option that starts with ``-j``; an
    older runner has no such line, no parallel mode, and runs serially by
    itself.

    The runner's output is kept in a file and only its last lines are
    printed: the summary is then what the harness captures, whatever
    the run printed before it.

    The list names each test by its full path, as the repository's own
    run does. run-tests.php writes the test's directory into ``{PWD}``,
    and opcache refuses a file cache that is not a full path: by a list
    of relative names the two file cache tests failed on a tree of
    php-history-0002, and each passed by its full path.
    """
    without = " ".join(f'! -path "$PWD/{path}"' for path in PHP_SUITE_EXCLUDED)
    return (
        "L=$(mktemp) && O=$(mktemp) && find \"$PWD\" -name '*.phpt' " + without
        + ' > "$L"'
        + " && J=\"\"; sapi/cli/php -n run-tests.php -h 2>&1"
          " | grep -q '^[[:space:]]*-j' && J=-j1;"
        + ' sapi/cli/php -n -d memory_limit=1G run-tests.php -n -q $J -l "$L"'
          ' -d open_basedir= -d output_buffering=0 > "$O" 2>&1;'
          ' rc=$?; tail -n 45 "$O"; rm -f "$L" "$O"; exit $rc')


#: Per-dataset TEST commands (sprint-25 decision 3: the corpus repo config
#: carries test commands where they exist — the same mechanism as the
#: production ``[tests]`` config). Used by the harness's post-hoc
#: output-tests probe: when the resolver's merge diverges from the oracle
#: but the project's OWN tests pass on the output tree, the case classifies
#: WORKING (sprint-25 decision 1: capybase only fixes conflicts — it never
#: writes or modifies tests — so tests passing is un-gameable evidence of
#: real-world merge value; oracle-convergence alone may be too strict).
#: Empty/absent = no test command (the probe stays None; the
#: preservation-based WORKING rule still applies). Bounded by the probe's
#: timeout; suites that cannot run in the sandbox fail honestly to None.
def _guzzle_suite_command() -> str:
    """Guzzle's PHPUnit suite, with the two servers its Makefile starts.

    One class of the suite talks to a mock server and to a small web
    server; the Makefile's ``test`` target starts both before phpunit. Run
    without them the suite reported 50 errors, all in that class. The
    command starts both, waits until each is listening (30 seconds at
    most), and stops both however phpunit ends.

    The web server's launcher is a script that starts the server process
    as its own child, so the launcher's children are signalled before the
    launcher itself: signalled first, the launcher exited and left the
    server running on its port, and the next case's server could not take
    it. A launcher that is gone, or a mock server that is gone, before the
    two are listening means the ports were taken: the run stops there.

    The tree carries no lock file, so composer resolves the dependencies
    from the registry when the command runs. The root package's version
    is not in the tree the harness materializes: composer reads it from
    the branch or tag at HEAD, and the constant in
    ``src/ClientInterface.php`` is where the repository keeps it. The
    trees of 2012 to 2019 are older than that constant, and composer
    resolves nothing for them on this machine with any version named;
    they are in corpus/UNBUILDABLE.md, as are the trees of May 2026
    that today's psr7 refuses.
    """
    major = ("$(grep -o -E 'MAJOR_VERSION = [0-9]+' src/ClientInterface.php"
             " | grep -o -E '[0-9]+').x-dev")
    return (
        f"export COMPOSER_ROOT_VERSION={major}; "
        'O=$(composer update --no-progress --no-interaction 2>&1) '
        "|| { printf '%s\\n' \"$O\" | tail -n 30; exit 1; }; "
        "node vendor/guzzlehttp/test-server/src/server.js >/dev/null 2>&1 & "
        "N=$!; "
        "./vendor/bin/http_test_server >/dev/null 2>&1 & P=$!; "
        "for i in $(seq 1 60); do "
        "ss -Hltn | grep -q ':8126 ' && ss -Hltn | grep -q ':10000 ' "
        "&& break; sleep 0.5; done; "
        "kill -0 $N 2>/dev/null && kill -0 $P 2>/dev/null "
        "|| { echo 'guzzle: a test server exited: port in use?' >&2; "
        "pkill -TERM -P $P 2>/dev/null; kill $N $P 2>/dev/null; exit 1; }; "
        "vendor/bin/phpunit; rc=$?; "
        "pkill -TERM -P $P 2>/dev/null; kill $N $P 2>/dev/null; "
        "wait $N $P 2>/dev/null; exit $rc")


def _laravel_suite_command() -> str:
    """Laravel's PHPUnit suite, run by the system's PHP 8.5.

    The tree carries no lock file, so composer resolves the dependencies
    from the registry when the command runs. The root package's version is
    not in the tree the harness materializes; the constant in
    ``src/Illuminate/Foundation/Application.php`` is where the repository
    keeps it. The test harness the suite runs on (orchestra/testbench)
    takes that version only as ``<major>.x-dev``: given the manifest's own
    alias, ``13.0.x-dev``, it refuses the root package.

    Both commands run as ``php8.5``, the system's PHP. It is the one on
    this machine with the intl, gd, gmp and pdo_mysql extensions that the
    manifest and the suite need; ``php`` on the PATH is a static build with
    none of intl. Composer is read from the PATH and given to that PHP: the
    static build's extensions are not the ones the suite runs with.

    One test class is left out: ``Illuminate\\Tests\\Redis\\RedisEventsTest``.
    In trees from before the repository gave it a guard (``b9bb152c76``) it
    doubles PHP's ``Redis`` class, which exists only when the redis
    extension is loaded. Loading that extension for its sake is no answer:
    ten other test files would then run against a Redis server that this
    machine does not have. The filter changes nothing on a tree where the
    class skips itself.
    """
    major = ("$(grep -o -E \"VERSION = '[0-9]+\" "
             "src/Illuminate/Foundation/Application.php"
             " | grep -o -E '[0-9]+').x-dev")
    return (
        f"export COMPOSER_ROOT_VERSION={major}; "
        'C=$(php8.5 "$(command -v composer)" update '
        '--no-progress --no-interaction 2>&1) '
        "|| { printf '%s\\n' \"$C\" | tail -n 30; exit 1; }; "
        "php8.5 vendor/bin/phpunit --filter '/^(?!.*RedisEventsTest)/'")


def _sqlite_suite_command() -> str:
    """sqlite's own quick test target where the tree has one, and its own
    ``make test`` where it does not, with the conventional limit on open
    files.

    The oserror tests of the suite open 2,000 database handles and expect
    to run out of descriptors, as a process does under the conventional
    soft limit of 1,024. The machine the trials run on hands a process half
    a million open files, and the three tests then cannot fail as they are
    written to: on a pristine tree of sqlite-history-0053 they were the
    only failures.

    The quick target is in the trees from 2015-06-10 on. The 52 merges
    before it have no such rule and offer ``make test`` instead: the same
    harness over the same test files, the fuzzers of the time before it,
    and the same summary line. The command asks make for the quick target
    before it chooses: ``make -n`` prints the recipe of a target the tree
    has and stops with no rule for one it does not.

    The runner of the one tree whose quick target goes through it takes
    its number of processes from NJOB and otherwise uses every core; the
    variable is set for it as for the rest. That tree is in
    corpus/UNBUILDABLE.md: its runner configures each test binary in a
    directory of its own and looks for Tcl's configuration file where the
    system tclsh was built to install it.

    CFLAGS sets -O1: the test binary is the amalgamation and the test
    sources in one, and every measured run built it that way.
    """
    return ("export NJOB=1; ulimit -n 1024; "
            "if make -n quicktest CFLAGS='-std=gnu99 -O1' >/dev/null 2>&1; "
            "then T=quicktest; else T=test; fi; "
            "make $T CFLAGS='-std=gnu99 -O1'")

def _redis_suite_command() -> str:
    """redis's own Tcl suite, one client at a time, in the layout its tree has.

    The trees from 2010-06 on carry the suite's runner,
    ``tests/test_helper.tcl``, and from 2011-09 the ``./runtest`` script in
    front of it. The runner starts a server of its own for each test file; one
    client, where several would each start theirs at once.

    The runner takes ``--clients`` from its later years on, and ``runtest``
    passes it through. The runners of 2010 to 2012 take no such option. From
    2011-09 to 2012-03 the helper starts its clients through a ``tclsh8.5``
    it names in its own text, as the ``runtest`` beside it does: a host need
    not have a Tcl by that name, so the command puts a link of the host's
    ``tclsh`` under it on the path for the run. The command asks the runner
    whether it knows the option. A runner without the option runs as the tree
    wrote it: serial before 2012, and with the sixteen clients the runner of
    2012-03 fixes.

    The merges of 2010-03 predate the runner. Their ``test-redis.tcl`` talks
    to one server that somebody else has started: its main part takes a host
    and a port, but its beginning and its end connect to 127.0.0.1 and 6379
    whatever it is given, and it empties the databases it finds there. The
    command starts the tree's own server there, on the loopback interface,
    waits until it answers, and stops it however the suite ends. Another
    holding that port makes the tree's server exit at once, so a server that
    is gone before it answers means the run stops there: the suite never
    talks to a server that is not the tree's own.
    """
    return (
        "H=tests/test_helper.tcl; "
        "if grep -q tclsh8.5 $H runtest 2>/dev/null; then D=$(mktemp -d); "
        "ln -s \"$(command -v tclsh)\" $D/tclsh8.5; PATH=$D:$PATH; "
        "trap 'rm -rf $D' EXIT; fi; "
        "if [ -f $H ] && grep -q -- --clients $H; then C='--clients 1'; else C=''; fi; "
        "if [ -f runtest ]; then ./runtest $C; "
        "elif [ -f $H ]; then tclsh $H $C; "
        "else C=$(mktemp); { echo bind 127.0.0.1; cat redis.conf; } > $C; "
        "./redis-server $C >/dev/null 2>&1 & P=$!; "
        "for i in $(seq 1 20); do "
        "./redis-cli ping 2>/dev/null | grep -q PONG && break; sleep 0.5; done; "
        "kill -0 $P 2>/dev/null || { echo \"redis: the tree server is gone before "
        "it answered on its default port\" >&2; rm -f $C; exit 1; }; "
        "tclsh test-redis.tcl; rc=$?; "
        "kill $P 2>/dev/null; wait $P 2>/dev/null; rm -f $C dump.rdb; exit $rc; fi")


#: Runs a shell command inside a pseudo-terminal of 40 rows and 100 columns,
#: as the controlling terminal of the child, relays what the child prints
#: with the terminal's line ends made newlines again, and exits with the
#: child's status. A harness has no terminal to give a suite.
_PTY_RUN_SOURCE = r"""\
import fcntl, os, pty, struct, sys, termios
pid, fd = pty.fork()
if pid == 0:
    os.execvp("sh", ["sh", "-c", sys.argv[1]])
fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 100, 0, 0))
out = sys.stdout.buffer
held = b""
while True:
    try:
        data = os.read(fd, 65536)
    except OSError:
        break
    if not data:
        break
    data = held + data
    # a CR at the end of one read may be the first half of CRLF, or a bare
    # CR: the next read decides which
    held = data[-1:] if data.endswith(b"\r") else b""
    if held:
        data = data[:-1]
    out.write(data.replace(b"\r\n", b"\n"))
    out.flush()
out.write(held)
out.flush()
_, status = os.waitpid(pid, 0)
sys.exit(os.waitstatus_to_exitcode(status))
"""


def _libuv_suite_command() -> str:
    """libuv's own suite, run inside a terminal.

    The family's trees are of 2011-12 to 2015-01. The thirty autotools
    merges from 2013-07 on run automake's ``make check``; the seventeen
    before them carry a hand-written Makefile whose ``make test`` compiles
    the runner and every test there, under the flags of their build.

    The suite goes through a pseudo-terminal because its ``tty`` test asks
    the terminal it has for a size and asserts a width over ten. A harness
    has no terminal to give it: on nine trees of the family it was the only
    test that failed (libuv-history-0056: "width=0 height=0"), and
    ``script`` is no help, since it hands the child a terminal of 0 by 0.
    The runner is the interpreter's own (``_PTY_RUN_SOURCE``).
    """
    runner = f"{shlex.quote(sys.executable or 'python3')} -c {shlex.quote(_PTY_RUN_SOURCE)}"
    # the suite is ONE argument to the runner: unquoted, `make check` reached
    # it as two, and the runner ran `make`
    return (f"if [ -f configure.ac ]; then {runner} \"make check\"; "
            f"else {runner} \"make test CFLAGS='-std=gnu99 -fpermissive'\"; fi")


#: The Rust crates' suite. The harness rewrites a ``-j`` a command carries
#: and adds none, and cargo without one builds on every core. Cargo runs
#: one test binary at a time, but the tests of a binary run on a thread
#: per core unless the binary is told otherwise: the arguments after the
#: second ``--`` are the binaries' own, and they reach the doctests too.
_CARGO_SUITE = "cargo test -j1 --workspace -- --test-threads=1"

def _serde_suite_command() -> str:
    """serde's own suite over the workspace, with today's rustc kept to
    warnings.

    The trees deny their own lints (``#![deny(missing_docs,
    unused_imports)]`` in ``serde/src/lib.rs``), and today's rustc reports a
    re-export that the compilers of the time took without a word: with the
    denial in force the trees of 2017 and 2021 do not compile. RUSTFLAGS
    ``--cap-lints=warn`` gives every crate of the build the silence of its
    own time; it turns no error into a pass.

    The trees of 2017-04 carry a crate that no stable compiler builds,
    ``test_suite/no_std`` (``#![feature(start)]``): it is built to show that
    the derive works without std on a nightly compiler, it holds no test, and
    the workspace's suite stops on it. The command leaves it out where the
    tree has it, by the name its manifest gives.
    """
    return (
        "export RUSTFLAGS=--cap-lints=warn; "
        "N=$(sed -n 's/^name = \"\\(.*\\)\"/\\1/p' "
        "test_suite/no_std/Cargo.toml 2>/dev/null); "
        "cargo test -j1 --workspace ${N:+--exclude \"$N\"} -- --test-threads=1")


def _nlohmann_suite_command() -> str:
    """nlohmann/json's own suite, built by the command itself, as fmt's is.

    The harness's own configure of a json tree leaves the tests off. The
    command configures a second build directory with them on, under the
    flags the trees need from today's compiler and C++ library:

    * ``-include cstdint``: the era's headers drew ``<cstdint>`` in without
      naming it, and today's no longer do.
    * ``-D_GLIBCXX_NO_ASSERTIONS``: GCC 15 turns the library's assertions
      on at ``-O0``, where the compilers these trees were written for had
      them off.
    * the SIGSTKSZ header: glibc takes a ``-DSIGSTKSZ`` given on the command
      line away again, and the old test framework sizes an array with it. A
      header included after ``<signal.h>`` pins it.

    The build goes on past ``test-allocator``, which today's C++ library
    rejects with a static assertion, and the suite leaves it out, with the
    tests that fetch from hosts on the public network (``download_test_data``
    itself and the ``cmake_`` consume tests). From 2020-05 on the tree's
    build downloads its test data (a pinned release on GitHub) with a target
    of its own: the command runs it. The trees of 2016-01 register no ctest
    run: there the one test program, built at the root of the build
    directory, runs.

    The suite's build directory is the command's own: one the command
    configured before (its cache is there) is removed first, so a test
    program that does not compile can never be an older one left by that
    build for the runner to pass. After the run the command prints the
    build's error lines, each distinct one once and the test it leaves out
    excepted, and exits with the run's code. A session's gate used to read
    "exit 8, Unable to find executable" with no error to give its repair
    ladder: the log held the error until the command returned.

    VERIFIED on one case of each of the family's 41 merge commits,
    2026-11-27: twenty pass, sixteen by ctest in 145 to 313 s and four of
    2016-01 by their one program in 16 to 18 s; the others are in
    corpus/UNBUILDABLE.md. That sweep ran the form before the three changes
    above; on a tree never built they read the same. The present form was
    verified 2026-12-01 on nlohmann-json-history-0006 both ways (the
    human's file passes as before; a resolution of the session's that keeps
    its test programs from compiling fails with its error named) and
    through the trial program on -0027.
    """
    return (
        "H=$(mktemp -d -p \"${TMPDIR:-/var/tmp}\"); printf '#include <signal.h>\\n#undef SIGSTKSZ\\n#define SIGSTKSZ 32768\\n' > $H/sigstksz.h; "
        "[ -e bt/CMakeCache.txt ] && rm -rf bt; "
        "cmake -S . -B bt -DJSON_BuildTests=ON -DBuildTests=ON -DJSON_MultipleHeaders=ON -DCMAKE_POLICY_VERSION_MINIMUM=3.5 "
        "-DCMAKE_CXX_FLAGS=\"-D_GLIBCXX_NO_ASSERTIONS -std=c++11 -fpermissive -Wno-error -include cstdint -include $H/sigstksz.h\" "
        ">/dev/null 2>&1 || { echo CONFIGURE_FAILED; exit 1; }; "
        "cmake --build bt -j1 -- -k > $H/build.log 2>&1; cmake --build bt --target download_test_data > $H/download.log 2>&1; "
        "if [ \"$(ctest --test-dir bt -N 2>/dev/null | grep -c 'Test #')\" = 0 ]; then bt/json_unit; R=$?; "
        "else ctest --test-dir bt --output-on-failure -j1 -E '^(test-allocator|download_test_data|cmake_)'; R=$?; fi; "
        "awk '/^ *\\[ *[0-9]+% *\\] / { skip = /test-allocator/ } "
        "!skip && /: (fatal )?error: |undefined reference/ && !seen[$0]++' $H/build.log | head -n 40; "
        "rm -rf $H; exit $R")

#: cargo's summary for one test binary. cargo exits nonzero when any binary
#: fails or errors, so with a zero exit one "ok" line that counts tests is a
#: green run. clap-history-0003: "test result: ok. 916 passed; 0 failed; 0
#: ignored; 0 measured; 0 filtered out; finished in 0.02s".
_CARGO_OK = r"test result: ok\. (?!0\b)\d+ passed; 0 failed"


C_TEST_COMMANDS: dict[str, str] = {
    # S29-163: the command SELF-CONFIGURES — the harvest's ran-None
    # class: ctest on a never-configured build dir, and the era cmake
    # needs the policy floor (S29-163's offline diagnosis: jsonc-0004's
    # suite passes 22/22 in 12.6s once configured).
    # The tree's build system decides which half runs. The cmake trees
    # (2020 on) configure, build and run ctest. The autotools trees (2012 to
    # 2016) carry no CMakeLists.txt: they run their own `make check`, with
    # the same late flag as their build (C_AUTOTOOLS_BUILD_COMMANDS).
    # VERIFIED on the autotools trees of jsonc-history-0010, -0012, -0013
    # and -0016 (2026-11-26): each passes its whole suite. One build job
    # (the machine is loaded).
    "jsonc-history": (
        "if [ -f CMakeLists.txt ]; then "
        "cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 "
        ">/dev/null 2>&1 && cmake --build build -j1 >/dev/null 2>&1 "
        "&& ctest --test-dir build --output-on-failure; "
        "else make check CFLAGS=\"$(sed -n 's/^CFLAGS = //p' Makefile) "
        "-Wno-error\"; fi"),
    # redis's own Tcl suite, one client at a time, in the layout its tree
    # has (_redis_suite_command).
    "redis-history": _redis_suite_command(),
    # libuv's own suite inside a terminal (_libuv_suite_command): `make
    # check` on an autotools tree, `make test` on one that carries the
    # hand-written Makefile.
    "libuv-history": _libuv_suite_command(),
    # sqlite's own quick test target, or `make test` on a tree that has no
    # such rule (_sqlite_suite_command). Both build the test binary in the
    # tree from the Tcl flags configure recorded (dataset_configure_flags
    # hands configure the extracted Tcl tree). VERIFIED on pristine trees
    # (2026-11-25): sqlite-history-0053 (60s), -0016 (97s) and -0008 (97s),
    # each "0 errors out of <N> tests". VERIFIED again on 2026-11-26, on
    # one case of each of the family's 106 merges: the quick target passed
    # on 37 trees in 48 to 216 seconds, `make test` on 20 in 81 to 147.
    "sqlite-history": _sqlite_suite_command(),
    # Rust crates: the case worktree IS the crate; cargo test with the
    # probe's timeout. Big suites (tokio) partial-run to a timeout → the
    # probe records None, not False (a timeout is not a test failure).
    # fmt's own tests, built and run by ctest. The tree is configured by the
    # command itself, with the tests on: the harness's own configure of a
    # fmt tree leaves them off. One build job (the machine is loaded).
    # VERIFIED on a pristine tree of fmt-history-0001 (2026-11-25): the
    # build took 111s and ctest printed "100% tests passed, 0 tests failed
    # out of 15".
    "fmt-history": (
        "cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 "
        "-DFMT_TEST=ON -DFMT_DOC=OFF >/dev/null 2>&1 "
        "&& cmake --build build -j1 >/dev/null 2>&1 "
        "&& ctest --test-dir build --output-on-failure"),
    # flask's own lock file installs its test group (uv is the repository's
    # own tool for that); pytest runs in that environment. VERIFIED on a
    # pristine tree of flask-history-0001 (2026-11-25): 492 tests passed in
    # 2.3 seconds. Only the three newest of the family's 51 merge commits
    # carry a lock file; the others are in corpus/UNBUILDABLE.md.
    "flask-history": (
        "uv sync --frozen >/dev/null 2>&1 "
        "&& uv run --no-sync pytest -q -p no:cacheprovider"),
    "guzzle-history": _guzzle_suite_command(),
    # The Rust crates' own suites: cargo test over the whole workspace,
    # default features, one build job (the machine is loaded). VERIFIED on
    # pristine trees (2026-11-25): clap-history-0003 in 231s and
    # axum-history-0005 in 99s on a cold tree, both exit 0, and every test
    # binary's summary read "test result: ok".
    "clap-history": _CARGO_SUITE,
    "axum-history": _CARGO_SUITE,
    # libgit2's own suite without the tests that reach the public network.
    # Its default run has a test named "online" that selects every test
    # which clones from third-party hosts: it passed in 168s on a good day,
    # and on a 2017 tree it hung on a host that did not answer. The three
    # runs selected here are the repository's local ones: offline, invasive
    # (the heavy local tests left out of the default run) and util. The
    # tree is configured by the command itself, and builds with one job
    # (the machine is loaded). VERIFIED on its newest tree (2026-11-25):
    # built in 110s at one job with a peak of 319 MB, and the three runs
    # passed in about 160s. The trees of 2017 define their suite as one run
    # that includes the online tests; the selection matches none of their
    # tests, so such a tree reads as no verdict.
    "libgit2-history": (
        "cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 "
        ">/dev/null 2>&1 && cmake --build build -j1 >/dev/null 2>&1 "
        "&& ctest --test-dir build --output-on-failure "
        "-R '^(offline|invasive|util)$'"),
    # sea-orm's own suite over the whole workspace, one build job, read by
    # cargo's summary. The command registered before ran the root crate
    # alone, quietly, and nothing read its result. VERIFIED on one case of
    # each of the family's 20 merge commits, 2026-11-27: eleven pass, in 46
    # to 108 s; the others are in corpus/UNBUILDABLE.md.
    "sea-orm-history": _CARGO_SUITE,
    "nlohmann-json-history": _nlohmann_suite_command(),
    # serde's own suite, today's rustc kept to warnings (_serde_suite_command).
    # VERIFIED on one case of each of the family's 23 merge commits,
    # 2026-11-27: ten pass, in 12 to 54 s; the others are in
    # corpus/UNBUILDABLE.md.
    "serde-history": _serde_suite_command(),
    # tokio's own suite over the whole workspace, one build job. The command
    # registered before selected the library's unit tests alone. VERIFIED on
    # one case of each of the family's 17 merge commits, 2026-11-27: four
    # pass, in 7 to 224 s; the others are in corpus/UNBUILDABLE.md.
    "tokio-history": _CARGO_SUITE,
    # duckdb's cmake registers NO ctest tests. The suite is the unittest
    # binary (build/test/unittest), which the default build already links;
    # the target step is a no-op on a built tree and builds the binary on
    # one that is not. VERIFIED on a pristine tree of duckdb-history-0447
    # (2026-11-25): the run took 232s and printed "All tests passed (377
    # skipped tests, 999633 assertions in 4361 test cases)" with exit 0.
    # The command registered before ran build/test/run, which the tree does
    # not build, so the suite never ran.
    "duckdb-history": (
        "cmake --build build --target unittest -j4 >/dev/null 2>&1 "
        "&& build/test/unittest"),
    "php-history": _php_suite_command(),
    "laravel-history": _laravel_suite_command(),
}

#: The proof of a green suite (2026-11-25). A registered test command earns a
#: PASS only when it exits 0 AND its output matches the family's pattern
#: here. A runner that exits 0 after selecting no tests, or whose summary
#: never printed, has not shown a passing suite; that run reads "no verdict"
#: (None), never a pass. Each pattern is the suite's own success line, copied
#: from a run on a pristine tree of the family. A pattern that names a count
#: refuses a zero count: a run that selected no tests has not passed a suite.
C_TEST_OK: dict[str, str] = {
    "duckdb-history": (
        r"All tests passed \(\d+ skipped tests, \d+ assertions in "
        r"(?!0\b)\d+ test cases\)"),
    # the runner's summary: no test failed, and some test passed
    "php-history": (
        r"Tests failed\s*:\s*0\s+\(\s*0\.0%\s*\)[\s\S]*?"
        r"Tests passed\s*:\s*(?!0\b)\d+"),
    # ctest's summary, or automake's for `make check` on the autotools
    # trees; a tree that ran no test has not run a suite.
    # jsonc-history-0006 (22 tests, 13s) and fmt-history-0001 (15 tests,
    # after an 111s build), both 2026-11-25; jsonc-history-0013 (12 tests
    # under valgrind, 51s), 2026-11-26.
    "jsonc-history": (
        r"(?m)^100% tests passed, 0 tests failed out of (?!0\b)\d+$"
        r"|^# TOTAL: (?!0\b)\d+\n# PASS:[ \t]+(?!0\b)\d+\n# SKIP:[ \t]+\d+"
        r"\n# XFAIL:[ \t]+\d+\n# FAIL:[ \t]+0\n# XPASS:[ \t]+\d+"
        r"\n# ERROR:[ \t]+0$"),
    "fmt-history": r"100% tests passed, 0 tests failed out of (?!0\b)\d+",
    # ctest's summary, or the line of the one test program of the 2016-01
    # trees: "All tests passed (8082 assertions in 27 test cases)".
    "nlohmann-json-history": (
        r"(?m)^100% tests passed, 0 tests failed out of (?!0\b)\d+$"
        r"|^All tests passed \((?!0\b)\d+ assertions in (?!0\b)\d+ test cases\)$"),
    # pytest's last line: some tests passed and nothing failed, errored or
    # was skipped wholesale. "1 failed, 491 passed" and "no tests ran" do
    # not match. flask-history-0001: "492 passed in 2.26s".
    "flask-history": (
        r"(?m)^\d+ passed\b"
        r"(?:, \d+ (?:skipped|xfailed|xpassed|deselected|warnings?))*"
        r" in [\d.]+s$"),
    # PHPUnit's summary, in both of its forms for a green run. A run with a
    # failure or an error prints "FAILURES!" or "ERRORS!" there instead.
    # guzzle-history-0007: "OK, but incomplete, skipped, or risky tests!
    # Tests: 2743, Assertions: 8105, Skipped: 11."
    "guzzle-history": (
        r"(?m)^OK(?: \((?!0\b)\d+ tests?, \d+ assertions?\)"
        r"|, but incomplete, skipped, or risky tests!\n"
        r"Tests: (?!0\b)\d+, Assertions: \d+"
        r"(?:, (?:Incomplete|Skipped|Risky): \d+)*\.)"),
    # PHPUnit 13's summary, as a laravel tree prints it for a green run:
    # "OK, but there were issues!" then "Tests: 16854, Assertions: 57635,
    # Warnings: 3, Skipped: 883." The warnings are PHP 8.5's, raised on the
    # framework's own source; PHPUnit exits 0 on them, so the repository's
    # own suite passes with them. A failure or an error prints "FAILURES!"
    # or "ERRORS!" in place of OK.
    "laravel-history": (
        r"(?m)^OK(?: \((?!0\b)\d+ tests?, \d+ assertions?\)"
        r"|, but (?:incomplete, skipped, or risky tests|there were issues)!\n"
        r"Tests: (?!0\b)\d+, Assertions: \d+(?:, [A-Z][a-z]+: \d+)*\.)"),
    # the runner's last line on a green run (redis-history-0002: "\o/ All
    # tests passed without errors!"), or the count the script of the 2010
    # trees prints (redis-history-0055: "175 tests, 175 passed, 0 failed").
    "redis-history": (
        r"(?m)^(?:\\o/ )?All tests passed without errors!"
        r"|^(?!0\b)\d+ tests, \d+ passed, 0 failed$"),
    "clap-history": _CARGO_OK,
    "axum-history": _CARGO_OK,
    "tokio-history": _CARGO_OK,
    "sea-orm-history": _CARGO_OK,
    "serde-history": _CARGO_OK,
    # ctest's summary; libgit2-history's newest tree: "100% tests passed, 0
    # tests failed out of 3".
    "libgit2-history": r"100% tests passed, 0 tests failed out of (?!0\b)\d+",
    # automake's lines for the one test of an autotools tree
    # (libuv-history-0001: "PASS: test/run-tests", then "1 test passed"), or
    # the last count of the hand-written Makefile's runner. That runner
    # exits with the number of its failures on every tree but the oldest:
    # libuv-history-0100's prints "[% 100|+  96|-   4]: Done." and exits
    # 0, so a zero exit there says nothing and the count does. The first
    # number is how far the run has got. The 2013 trees count the TODO and
    # the skipped tests after the failures ("|T   0|S   0").
    "libuv-history": (
        r"(?m)^(?:PASS: test/run-tests|1 test passed)$"
        r"|\[%\s*\d+\|\+\s*(?!0\b)\d+\|-\s*0"
        r"(?:\|T\s*\d+\|S\s*\d+)?\]: Done\."),
    # the test binary's summary. sqlite-history-0053: "0 errors out of 137181
    # tests"; sqlite-history-0027 ends its line with the platform.
    "sqlite-history": r"(?m)^0 errors out of (?!0\b)\d+ tests",
}

#: Seconds a family's suite may take. Past it the run reads None: a suite
#: that could not finish says nothing about the merge.
C_TEST_TIMEOUT: dict[str, int] = {
    "duckdb-history": 1800,
    "php-history": 1800,
    "jsonc-history": 1800,
    "fmt-history": 1800,
    "nlohmann-json-history": 1800,
    "flask-history": 1800,
    "guzzle-history": 1800,
    "clap-history": 1800,
    "axum-history": 1800,
    "tokio-history": 1800,
    "sea-orm-history": 1800,
    "serde-history": 1800,
    "sqlite-history": 1800,
    "libgit2-history": 1800,
    "laravel-history": 1800,
    # libuv-history-0001's suite, the longest of the family, took 99s.
    "libuv-history": 600,
    # redis-history-0002's suite took 976s at one client.
    "redis-history": 2400,
}

_DEFAULT_TEST_TIMEOUT = 1800


def suite_verdict(dataset: str, returncode: "int | None",
                  output: str) -> "bool | None":
    """Read one run of a family's registered test suite.

    True — exit 0 and the family's success line in the output.
    False — the suite ran and did not pass (a nonzero exit).
    None — no verdict about the merge: the run did not finish, or it exited
    0 without the success line.
    """
    if returncode is None:
        return None
    if returncode != 0:
        return False
    pattern = C_TEST_OK.get(dataset)
    if not pattern or not re.search(pattern, output or ""):
        return None
    return True


def suite_command(dataset: str) -> str:
    """The family's registered test command, as a case is given it."""
    return (C_TEST_COMMANDS.get(dataset) or "").strip()


def family_registration(dataset: str) -> "dict | None":
    """A family's registered verification, or None when it has none.

    A case may run in a trial only when its family is registered here:
    a test-suite command in ``C_TEST_COMMANDS`` and the success line that
    proves a green run of it in ``C_TEST_OK``. A command whose result
    cannot be read could never be graded, so it is no registration. The
    build and prepare commands are the ones the trial program already
    resolves for the family.
    """
    test = suite_command(dataset)
    ok = (C_TEST_OK.get(dataset) or "").strip()
    if not test or not ok:
        return None
    return {
        "test": test,
        "test_ok": ok,
        "test_timeout": int(C_TEST_TIMEOUT.get(dataset, _DEFAULT_TEST_TIMEOUT)),
    }


C_PREPARE_COMMANDS: dict[str, str] = {
    "redis-history": "",
    "jsonc-history": "cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
    "sqlite-history": "./configure && make -j{jobs}",
    # Sprint-26 A3 (era recovery): BuildTests=OFF removes doctest's
    # altStackMem[4*SIGSTKSZ] (glibc made SIGSTKSZ non-constant) AND the 2
    # allocator_traits-drift errors in unit-allocator — both lived in the
    # test tree. The CXX flags demote the type_error::create mismatches to
    # warnings. VERIFIED offline: rc=0, zero errors, full 38/38 recovery.
    # TRIAL-R79 forensics (nlohmann-0055): the era flag is
    # era-CONDITIONAL — deep-history CMakeLists names the option
    # BuildTests (sha 8d88a1da line 8), the modern name
    # JSON_BuildTests postdates it, and CMake SILENTLY IGNORES
    # unknown -D vars — so deep-history eras built the tests
    # anyway and died on catch.hpp's altStackMem (the exact error
    # Sprint-26 A3's flag exists to suppress). BOTH names ride now
    # (the unknown one is ignored per era — harmless by CMake's
    # own contract).
    # 2026-11-28: -include cstdint, as the suite's own build has it. The
    # tree of nlohmann-json-history-0071 (2015-01) uses the fixed-width
    # integer types without naming <cstdint>, which the headers of its
    # time drew in; without the include that tree does not build here.
    "nlohmann-json-history": "cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON -DJSON_BuildTests=OFF -DBuildTests=OFF -DCMAKE_CXX_FLAGS='-DSIGSTKSZ=32768 -std=c++11 -fpermissive -Wno-error -include cstdint'",
    "clickhouse-history": "cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
    # S30-174: duckdb is a UNITY build (sources compile inside
    # build/**/ub_*.cpp TUs) — the export is what lets the per-unit
    # real-semantics gate resolve a source to its unity TU at all.
    "duckdb-history": "cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
}


# ---------------------------------------------------------------------------
# Era-aware (prepare, build) resolution — the single decision shared by
# the eval harness's build gate and the corpus oracle-build checks (moved from
# scripts/live_eval_realworld.py so the two cannot drift; DEF-4 completion).
# ---------------------------------------------------------------------------


def harness_jobs() -> int:
    """R51-IC4 (TRIAL-R51's order): the harness owns build parallelism.

    A case tree's Makefiles decide correctness, not speed — the build
    commands the harness mints run at the EVAL's parallelism, never at
    the host's cpu_count. The R51 driver: ``make -j12`` minted from a
    12-core host — twelve concurrent compilers against a
    memory-pressured box is the OOM class (the R51 backfill screen died
    to it), and a parallel make swallows per-file gcc diagnostics
    (D0's blind-gate disease — sprint-23). Launch-time override:
    ``CAPYBASE_BUILD_JOBS`` (an int >= 1); the default is 1 — serial
    builds give deterministic attribution and bounded memory.
    """
    raw = os.environ.get("CAPYBASE_BUILD_JOBS", "")
    try:
        n = int(raw)
    except ValueError:
        return 1
    return n if n >= 1 else 1


#: Every -j/--jobs token shape a minted command can carry: ``-j12``,
#: ``-j 12``, bare ``-j`` (make's UNLIMITED — worse than any -jN), and
#: make/ninja's long forms ``--jobs=12`` / ``--jobs 12``. The lookbehind
#: keeps the pattern out of longer tokens (``-Dj12``, ``--jobsfile``);
#: the lookahead (RR46-03) makes the bare ``-j`` arm placeholder-safe —
#: a ``-j`` immediately followed by a non-digit/non-space (``-j{jobs}``)
#: is an UNRESOLVED TEMPLATE, not a jobs token: rewriting it mangles the
#: command to ``-j1{jobs}`` and make receives a goal named ``{jobs}``.
#: Templates are the formatter's business; the clamp runs on resolved
#: commands.
_JOBS_TOKEN_RE = re.compile(
    r"(?<![\w-])(?:-j(?![^\s\d])(?:\s*\d+)?|--jobs(?:\s*=|\s+)\s*\d+)")


def clamp_build_jobs(cmd: str) -> str:
    """Rewrite every -j/--jobs token in ``cmd`` to ``-j<harness_jobs()>``.

    The clamp is a no-op on commands without a jobs token (they are
    already serial — make defaults to one job), and never touches the
    era-verified CC/CFLAGS stack around the token (redis's C18 flags
    ride along verbatim; only the parallelism is overridden).
    """
    if not cmd:
        return cmd
    return _JOBS_TOKEN_RE.sub(f"-j{harness_jobs()}", cmd)


#: Per-dataset era CFLAGS (sqlite's K&R-era sources need gnu99).
C_DATASET_CFLAGS: dict[str, str] = {
    "sqlite-history": "-std=gnu99",
    # libuv's autotools trees (2013-07 to 2015-01): the Makefile era's two
    # flags (C_BUILD_COMMANDS), and the feature test macros of the glibc
    # those trees were written against. Without one, libuv-history-0001's
    # suite fails its fs_fstat test; with -D_BSD_SOURCE alone, the 2013
    # trees stop on an undeclared setgroups (both measured, 2026-11-27).
    "libuv-history": "-std=gnu99 -fpermissive -D_DEFAULT_SOURCE -D_BSD_SOURCE",
}

#: Per-dataset build commands for autotools trees (a configure.ac or a
#: Makefile.am): each takes the place of the gate's generic ``make``. Only
#: json-c-history has one. Its trees of 2012 to 2016 build with -Werror, and
#: today's gcc warns where the era's compilers were silent (calloc's argument
#: order, an unused operand), so the gate dies on the first file. The tree's
#: configure writes its own -Werror AFTER the CFLAGS the caller exports, so
#: a flag exported there changes nothing (measured); it has to come last, on
#: make's command line, after the tree's own CFLAGS read back from the
#: Makefile configure wrote. VERIFIED on the trees of jsonc-history-0010,
#: -0012, -0013 and -0016 (2026-11-26): each builds and passes `make check`.
C_AUTOTOOLS_BUILD_COMMANDS: dict[str, str] = {
    "jsonc-history": (
        "make -j1 CFLAGS=\"$(sed -n 's/^CFLAGS = //p' Makefile) -Wno-error\""),
}

#: Per-dataset bootstrap scripts for autotools trees that carry their own in
#: place of what ``autoreconf -fi`` does: the autotools arm runs the tree's
#: script, then configures and builds as before. Only libuv-history has one.
#: Its configure.ac includes m4/libuv-extra-automake-flags.m4, a file the
#: repository never tracked: the tree's autogen.sh writes it, then runs
#: libtoolize, aclocal, autoconf and automake. With autoreconf the prepare
#: stops at once on the missing include (the tree of libuv-history-0001:
#: autoreconf_rc=1, configure_rc=1).
C_AUTOGEN_COMMANDS: dict[str, str] = {
    "libuv-history": "sh autogen.sh",
}

def era_include_home() -> Path:
    """Where the harness keeps the era headers when the environment names
    nowhere: under the user's cache directory.

    The tree is a cache, not scratch. It lived under /tmp, which is memory
    on the machine the trials run on. /var/tmp is not its place either:
    systemd deletes every file there that was not read for 30 days, one at
    a time, and the prefix is trusted for as long as its directory exists.
    The cargo cache met that cleaner first (``cargo_cache_home`` in the
    trial program).
    """
    base = os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")
    return Path(base) / "capybase-era-includes"


def era_include_prefix() -> Path:
    """The prefix the era headers are read from.

    RR46-28: the include prefix is env-overridable — a fixed path in a
    world-writable directory is a local-trust hazard (a planted tcl.h on a
    multi-user box compiles into oracle builds); CAPYBASE_ERA_INCLUDE_PREFIX
    points the passive reader at the run's own trusted root (the eval's
    eager extractor writes there). An empty value names nowhere and reads
    as unset.
    """
    return Path(os.environ.get("CAPYBASE_ERA_INCLUDE_PREFIX")
                or era_include_home())


#: Sprint-26 A1: extra INCLUDE paths per dataset, extracted from .debs
#: (no root: ``apt-get download tcl8.6-dev && dpkg-deb -x``). The sqlite
#: tclsqlite.c cases need tcl.h — VERIFIED: sqlite-0065 builds rc=0 with
#: this path + gnu99. Populated EAGERLY by the eval harness (a network
#: fetch — lives there, not here); this module only READS the prefix.
#: Empty when the extraction isn't available (those cases stay era-dead
#: honestly).
DATASET_INCLUDE_PREFIX = era_include_prefix()
DATASET_EXTRA_INCLUDES: dict[str, list[str]] = {
    "sqlite-history": ["tcl8.6"],  # -> DATASET_INCLUDE_PREFIX/tcl8.6
}


def dataset_include_flags(dataset: str) -> str:
    """'-I<prefix>/tcl8.6' style flags for the dataset's era headers.

    PASSIVE — reads whatever the eval harness already extracted; never
    fetches. The corpus suite is deterministic-only by contract.
    """
    if dataset not in DATASET_EXTRA_INCLUDES:
        return ""
    flags = []
    for sub in DATASET_EXTRA_INCLUDES[dataset]:
        p = DATASET_INCLUDE_PREFIX / sub
        if p.is_dir():
            flags.append(f"-I{p}")
    return " ".join(flags)


def dataset_configure_flags(dataset: str) -> str:
    """Arguments a dataset's ``configure`` takes on this machine.

    sqlite's configure looks for Tcl's configuration in the system's
    directories. Finding none, it prints that the regression tests cannot
    be executed, and gives the makefile neither the include flags nor the
    library flags for Tcl: the test binary then fails on ``tcl.h``. The
    Tcl dev tree the trial program extracted holds that configuration. Its
    path is known only once the tree exists (``CAPYBASE_TCL_CONFIG_SH``),
    which is why the argument is composed here and is not held in a table.

    Empty for every other dataset, and when no tree was extracted.
    """
    if dataset != "sqlite-history":
        return ""
    config = os.environ.get("CAPYBASE_TCL_CONFIG_SH", "").strip()
    if not config:
        return ""
    return f" --with-tcl={os.path.dirname(config)}"


def _c_build_pair(has_cmake: bool, has_autotools: bool, has_configure: bool,
                  has_makefile: bool, dataset: str,
                  default_prepare: str,
                  has_era_buildconf: bool = False) -> tuple[str, str]:
    prepare, build = _c_build_pair_uncapped(
        has_cmake, has_autotools, has_configure, has_makefile, dataset,
        default_prepare, has_era_buildconf=has_era_buildconf)
    return clamp_build_jobs(prepare), clamp_build_jobs(build)


def _c_build_pair_uncapped(has_cmake: bool, has_autotools: bool,
                           has_configure: bool, has_makefile: bool,
                           dataset: str, default_prepare: str,
                           has_era_buildconf: bool = False) -> tuple[str, str]:
    """The (prepare, build) decision, given a tree's build-system flags.

    C repos change build systems across their history (json-c moved from
    autotools to cmake). The per-dataset ``default_prepare`` is preferred,
    but when its prerequisite is absent we fall back to a working
    alternative so the build gate isn't a false rejector.

    R51-IC4: whatever arm decides, BOTH returned commands leave through
    :func:`clamp_build_jobs` — every arm's parallelism (the minted
    ``make -j{jobs}`` AND the era-verified verbatim ``-j4`` entries)
    is overridden to the harness's own jobs count.

    Detection order:
      1. cmake  — CMakeLists.txt present → cmake -B build ... / cmake --build build
      2. autotools — configure.ac or Makefile.am present → the tree's own
         bootstrap where the dataset names one (C_AUTOGEN_COMMANDS), else
         autoreconf; then configure / make
      3. pre-configured — a ``configure`` script exists → ./configure / make
      4. ready — a Makefile exists (redis) → (no prepare) / make
      5. unknown → (no prepare) / true (brace-balance + gcc -fsyntax-only only)
    """
    import os as _os

    if has_cmake:
        # Default prepare is cmake; use it. Build with cmake --build.
        if default_prepare and "cmake" in default_prepare:
            return default_prepare, "cmake --build build"
        # RR46-28: consult C_BUILD_COMMANDS' era-verified entry (the
        # jsonc -Wno-error override was unreachable here — a cmake-era
        # jsonc oracle build recorded false oracle-dead while the eval
        # gate's own fallback honored the entry; the two seats diverged)
        _verified = C_BUILD_COMMANDS.get(dataset)
        if _verified and "cmake" in _verified:
            return ("cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5",
                    _verified)
        return ("cmake -B build -S . -DCMAKE_POLICY_VERSION_MINIMUM=3.5",
                "cmake --build build")
    if has_autotools:
        # Generate configure from configure.ac, run it, then build derived
        # headers only (not the full project — that takes too long for
        # the case budget). The headers (parse.h, opcodes.h, sqlite3.h, etc.)
        # are needed for gcc -fsyntax-only verification. The build_cmd stays
        # "make -j{jobs}" so verify_file can do targeted builds (.lo/.o).
        # The job count is resolved in Python (not $(nproc)) because the
        # TestRunner invokes the pre_continue command WITHOUT a shell —
        # a literal -j$(nproc) argument is an invalid make option (usage
        # text, rc=2, no attributable error lines). R51-IC4: the count is
        # the HARNESS's own (default 1, CAPYBASE_BUILD_JOBS at launch) —
        # never the host's cpu_count (the -j12 OOM/diagnostic-swallow
        # class); the wrapper clamps the returned pair regardless.
        _jobs = harness_jobs()
        _cflags = f"{C_DATASET_CFLAGS.get(dataset, '')} " \
                  f"{dataset_include_flags(dataset)}".strip()
        # export: the ';' between autoreconf and configure would otherwise
        # scope the env prefix to autoreconf only (verified: without export,
        # configure omits -std from CFLAGS/BCC and lemon.c fails again).
        _env = f"export CFLAGS='{_cflags}'; " if _cflags else ""
        _tcl = dataset_configure_flags(dataset)
        # S30-140: THE ERA-LIBTOOL CLASS (the php-src shape). Trees
        # that COMMIT their own build machinery (build/libtool.m4 +
        # build/ltmain.sh pinned at the merge revision) ship their own
        # bootstrap — ./buildconf regenerates configure from THOSE
        # macros and never invokes host libtoolize, keeping both
        # halves era-consistent. The generic autoreconf -fi below
        # instead mixes host-2.5.4 ltmain with the era-pinned LT_INIT
        # and every libtool invocation dies at build time ("libtool:
        # Version mismatch error" — the s29 php six: six merge-
        # attributed escalations that were environment). VERIFIED on
        # the class: php 0056/0062/0127's merge trees buildconf +
        # configure rc=0 and the conflicted files' .lo objects compile
        # through the generated libtool, where the autoreconf prepare
        # dies with Error 63 on the first object. --force is required:
        # without it buildconf declines on release-shaped AC_INIT
        # ("Configure files are missing").
        if has_era_buildconf:
            return (
                f"{_env}./buildconf --force >/dev/null 2>&1; _cb_bc=$?; "
                f"./configure >/dev/null 2>&1; _cb_cfg=$?; "
                "printf 'buildconf_rc=%d configure_rc=%d\\n' "
                "\"$_cb_bc\" \"$_cb_cfg\" >&2; "
                "test 0 -eq \"$_cb_cfg\" || (exit \"$_cb_cfg\")",
                f"make -j{_jobs}")
        # S30-4b: autoreconf's rc used to die inside this string — its
        # >/dev/null 2>&1 plus the `;` discarded it where even the
        # harness's prepare diagnostics couldn't see it (the libtool
        # era-drift class was diagnosable only from gate-side symptoms).
        # The per-part rcs now printf onto stderr — the _PREPARE_DIAG
        # tail carries them on success AND failure — while the string
        # still ENDS with configure's rc (`test || (exit "$_cb_cfg")`
        # propagates it verbatim): standalone in the harness the rc IS
        # configure's rc; composed with `&& make` in corpus/checks.py
        # make stays gated on configure exactly as before (an
        # autoreconf-alone failure remains non-fatal there, as today).
        # A dataset's own bootstrap (C_AUTOGEN_COMMANDS) takes autoreconf's
        # place in the first step; the diagnostic keeps its first label.
        return (
            f"{_env}{C_AUTOGEN_COMMANDS.get(dataset, 'autoreconf -fi')} "
            f">/dev/null 2>&1; _cb_ar=$?; "
            f"./configure{_tcl} >/dev/null 2>&1; _cb_cfg=$?; "
            f"printf 'autoreconf_rc=%d configure_rc=%d\\n' "
            f"\"$_cb_ar\" \"$_cb_cfg\" >&2; "
            f"test 0 -eq \"$_cb_cfg\" || (exit \"$_cb_cfg\")",
            C_AUTOTOOLS_BUILD_COMMANDS.get(dataset) or f"make -j{_jobs}")
    if has_configure:
        _jobs = harness_jobs()
        _cflags = f"{C_DATASET_CFLAGS.get(dataset, '')} " \
                  f"{dataset_include_flags(dataset)}".strip()
        _env = f"export CFLAGS='{_cflags}'; " if _cflags else ""
        return (f"{_env}./configure{dataset_configure_flags(dataset)} "
                ">/dev/null 2>&1",
                f"make -j{_jobs}")
    if has_makefile:
        # A ready-Makefile tree. If the static per-dataset map carries an
        # era-VERIFIED command (redis: the C18 stack — -lm link order,
        # -fno-common, gnu99 hiredis — verified in sprint-26), use it
        # verbatim; scaling -j UP is unverified territory for old
        # Makefiles, and R51-IC4 clamps it DOWN to the harness's own
        # jobs at the wrapper anyway — the verified FLAGS ride verbatim,
        # only the parallelism is overridden. (Redis 0040/0047/0048 fail
        # DETERMINISTICALLY at any -j — gcc 15 rejects their era
        # const/struct-drift code — honest oracle records, not
        # build-system issues.)
        _verified = C_BUILD_COMMANDS.get(dataset)
        if _verified:
            return "", _verified
        _jobs = harness_jobs()
        return ("", f"make -j{_jobs}")
    # Unknown build system — no whole-tree gate. The CcsSyntaxValidator
    # (gcc -fsyntax-only) still gates per-unit; brace-balance is the only
    # whole-file check. This is honest (we can't build what we can't detect).
    return ("", "true")


def resolve_c_build(repo: Path, dataset: str,
                    default_prepare: str) -> tuple[str, str]:
    """Probe an extracted tree's build system; return (prepare, build).

    ``prepare`` runs once before the in-loop gate; ``build`` is the
    gate command. Both use ``shell=True``.
    """
    has_cmake = (repo / "CMakeLists.txt").exists()
    has_autotools = ((repo / "configure.ac").exists()
                     or (repo / "Makefile.am").exists())
    has_configure = ((repo / "configure").exists()
                     and bool((repo / "configure").stat().st_mode & 0o111))
    has_makefile = (repo / "Makefile").exists()
    has_era_buildconf = (
        (repo / "buildconf").exists()
        and bool((repo / "buildconf").stat().st_mode & 0o111)
        and (repo / "build" / "ltmain.sh").exists())
    return _c_build_pair(has_cmake, has_autotools, has_configure,
                         has_makefile, dataset, default_prepare,
                         has_era_buildconf=has_era_buildconf)


def resolve_c_build_at_sha(clone: Path, sha: str, dataset: str,
                           default_prepare: str) -> tuple[str, str]:
    """Same decision, probed via ``git ls-tree`` at a commit (no worktree).

    For oracle-build checks that materialize a worktree only to build in
    it: the probe reads the tree's top-level entries + modes straight from
    the object store.
    """
    out = _git(clone, "ls-tree", "--", sha)
    if out.returncode != 0:
        # Unresolvable sha — treat as an unknown build system (honest
        # decline, the caller's worktree add will fail loudly anyway).
        return "", "true"
    names: set[str] = set()
    exec_names: set[str] = set()
    for line in out.stdout.splitlines():
        # "<mode> <type> <oid>\t<name>" — top level only (no slash in name).
        meta, _, name = line.partition("\t")
        if not name or "/" in name:
            continue
        names.add(name)
        if meta.startswith("100755"):
            exec_names.add(name)
    era_buildconf = "buildconf" in exec_names
    if era_buildconf:
        # the top-level scan skips subdirectories by design; the
        # committed-machinery half of the class lives under build/
        sub = _git(clone, "ls-tree", "--", sha, "build/ltmain.sh")
        era_buildconf = (sub.returncode == 0
                         and bool(sub.stdout.strip()))
    return _c_build_pair(
        "CMakeLists.txt" in names,
        "configure.ac" in names or "Makefile.am" in names,
        "configure" in exec_names,
        "Makefile" in names,
        dataset, default_prepare,
        has_era_buildconf=era_buildconf)
