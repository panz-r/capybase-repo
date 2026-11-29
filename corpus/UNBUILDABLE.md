# UNBUILDABLE — cases excluded from live evals

Directive (2026-11-19): cases whose materialized tree cannot build
carry no signal on capybase capability; they are marked here and
excluded from every eval draw — TWICE: the trial-selection scripts
subtract this list (a select script greps the fenced block below),
and the harness itself skips registered ids in load_cases (an
explicit `--case` request for one is a loud refusal, never a silent
skip). This file lives in corpus/ (tracked) because the corpus data
under extracted-testdata/ is gitignored by design — a register
beside the cases would be invisible to git.

Until 2026-11-26 exclusion kept the case JSONs and revoked only eval
inclusion. On that day the user directed that every case which cannot
pass on this machine leave the corpus whole: the case files of the ids
below are deleted, and a family none of whose cases can pass leaves the
fetch registry and loses its clone as well. The ids stay listed, as
refusals: a re-mine cannot return a case to the draw without a new
measurement, and a request for one by name is still refused here.

(2026-11-29, the user's direction, for now: a case is picked only when an
oracle of it is measured to pass here — the human's resolution put in the
conflict's place, then the registered build and the registered suite. The
measure is how much of what a human's resolution solves here capybase solves;
that the pick leaves out every other case is a limitation accepted for now. A
measurement that comes out red says that the human's resolution does not
build or pass on this machine; it does not say that no resolution could, and
by itself it is not a reason for a case to leave the corpus. duckdb-history's
cases are listed under that day's rule: they keep their files, and are
withheld from a draw until an oracle of theirs is measured to pass.)

Four classes, one eval disposition (the class distinction stays
recorded — class B is revisitable if the materialization improves, and
class D if the family's registered suite changes):

## Class A — genuinely unbuildable upstream (103 cases)

The upstream tree AT THE MERGE SHA is self-inconsistent; no
environment, dependency, or flag can cure first-party source that
cannot compile. Verified statically against the shas (blob:none
clone, blobs fetched at the merge sha itself):

- `duckdb-history-0117`, `duckdb-history-0118` — both conflict files
  of upstream merge `101beb7937c952b97fa4e4738fbbe6a80bf8bb1e`.
  `src/include/duckdb/parser/peg/compiled_grammar.hpp:51` declares
  member `PEGTransformerFactory transformer_factory;`; the class's
  ONLY constructor is `explicit PEGTransformerFactory(ParsedGrammar&)`
  (`peg_transformer.hpp:8486`; copy ctor deleted at :4809; no `#if`
  guards around either seat); and `compiled_grammar.cpp:14-16`'s
  member-init list omits the member — the default construction the
  gate reported (`no matching function for call to
  'PEGTransformerFactory::PEGTransformerFactory()'`). A
  feature-branch mid-refactor state harvested from inside duckdb's
  PEG-parser development window.

## Class B — harness era-mix, not the corpus (11 cases)

The upstream tree at each sha is SELF-CONSISTENT for exactly the
symbols the gate failed on; the `legacy_flattened` materialization
(upstream@merge^1 archive + topic cumulative overlays + both-changed
3-way merges) mixed eras. These upstream states DO build — exclusion
is an eval-budget decision (they self-report honestly as
INFRA_LOST and never count against capability), not a corpus-truth
claim. Revisit if a toolchain-probe-failure → merge-baseline retry
ever lands:

- `duckdb-history-0004` — sha `d5af39378cda`:
  `RewriteCorrelatedAggregates` IS declared at the sha
  (`rewrite_correlated_expressions.hpp:40`) and `replacement_map`
  maps to `CorrelatedAggregateReplacement`
  (`flatten_dependent_join.hpp:88`), not the `ColumnBinding` the
  gate error named; the materialized tree carried an older `.hpp`.
- `duckdb-history-0129` — sha `80e1a1ad012c`: `GetTokenizer` IS
  defined at the sha (`compiled_grammar.hpp:22`) and called
  (`parser.cpp:283`); the materialized tree paired a new `parser.cpp`
  with an older header.
- `duckdb-history-0133` — sha `d63cfed8424e`: the sha's own
  `matcher.cpp` is 72 lines with ZERO `CreateMatcher` definitions;
  the materialized one defined it at :438 AND :1171 — the
  both-changed 3-way merge kept both sides' additions of the same
  function.
- `duckdb-history-0134` — sha `cbff19dc8662`: the flight error's
  "previous definition `matcher.hpp:96`" names a line that does not
  exist at the sha — `matcher.hpp` there carries no `MatcherToken`
  definition; the materialized tree carried the older monolithic
  `matcher.hpp` alongside the topic's new `matcher_token.hpp`.
- `duckdb-history-0149` — sha `b94cd56fe58c`: the sha's own
  `logical_types-c.cpp` never calls `SetAlias`; the call rode an
  era-mixed copy.

(Not unbuildable: `duckdb-history-0094` — ORACLE_DIVERGENT, it runs.
Already cured: `protobuf-history-0046/0049` — the R58
sibling-conflict marker class, fixed by `_resolve_sibling_conflicts`.)

## Class B evidence, ran-and-escalated shape (documented, NOT excluded)

TRIAL-R79's two ESCALATEs are the same era-mix root with a milder
presentation — the tree's LANDABILITY is broken (the pre-continue
build can never pass) while SCORING still measures the model (the
scoring build excuses sibling-only errors). They carried real eval
signal (both resolutions oracle-perfect), so they are documented
here rather than excluded; they will not re-run (the never-run
roster advances past them):

- `duckdb-history-0189` — sha `691ff1f66e16`: sibling
  `enum_util.cpp` fails (`V1_4_5` not a member) because the
  materialized `storage_info.hpp` lacks the member the sha's own
  copy DEFINES (`:139, V1_4_5 = 67`) — era-mix at **413**
  both-changed overlay paths (the registered five carry single
  digits; the deep-history cap-raise cases mix eras far more than
  the recent-history originals ever did).
- `nlohmann-json-history-0055` — sha `8d88a1da2a36`: the
  pre-continue build died on `catch.hpp`'s `altStackMem` because
  the era's CMake names the tests option `BuildTests` (line 8) —
  the prepare's `-DJSON_BuildTests=OFF` postdates the era and CMake
  silently ignores unknown `-D` vars. FIXED (the environment-fix
  class): the prepare now passes BOTH option names.

Watch: if the ran-and-escalated shape recurs across the deep-history
batches, the pre-merge baseline's `both_changed` overlay deserves a
materialization review of its own.

## libgit2-history: the twenty-seven of its thirty-one that do not pass

(2026-11-26.) Each case's own tree was built and given the family's
registered suite, through the harness's own materialization. Four pass:
`libgit2-history-0003`, `-0004`, `-0005` and `-0007`. The rest are
excluded, in three groups.

The tree a trial builds for a case is the state a rebase stops in: the
first parent's tree with the other side's changes to every file but the
conflict's. A case is dead when nothing written in the one conflicted file
can make that state compile. To tell the first group from the second, each
merge commit's own tree was built here as well.

### Class A, the merge commit's own tree does not build (13 cases)

- `libgit2-history-0011` through `-0018`: eight conflict files of one
  merge, `570ef74a07`. Its `src/libgit2/commit.c` defines
  `git_commit__parse_ext` against a declaration with another signature.
  The repository's next commit is `Fix merge error`, and the one after it
  `Remove stray comma`.
- `libgit2-history-0019` — `68bbcefd35`: `include/git2/repository.h`
  names the type `git_oidarray`, which no header of that tree defines.
  The repository's next commit is `remove build errors`.
- `libgit2-history-0021` — `52ba17f3d6`: `include/git2/common.h` names
  `GIT_OPT_ENABLE_SHALLOW`, which the enumeration of that tree does not
  have. The repository's next commit is `fix build errors`.
- `libgit2-history-0020` — `09acf69865`: `src/libgit2/commit.c` fails to
  link on `git_oid__parse`.
- `libgit2-history-0001` and `-0002`: two conflict files of one merge,
  `8ceb52bcc8`. Its `src/libgit2/config.c` uses
  `GIT_CONFIG_LEVEL_PROGRAMDATA`, which that tree no longer defines. The
  repository's next commit is `win32: complete removal of PROGRAMDATA`.

### Class B, the merge commit's tree builds and the rebase's does not
(6 cases)

- `libgit2-history-0006`, `-0008` and `-0009`: `src/libgit2/libgit2.c`
  calls `git_error_global_init`, which the tree no longer declares.
- `libgit2-history-0010` — `190a4c55df`: the library fails to link. The
  merge kept the topic's `src/libgit2/transports/auth_ntlmclient.c` and
  dropped upstream's `auth_ntlm.c`; the rebase's tree holds both, and
  each defines `git_http_auth_ntlm`.
- `libgit2-history-0022` and `-0029`: merges of the main line into
  branches that still carry `src/buf_text.h`, from before `d525e063b`
  removed it. The other side's `src/buffer.h` is laid over that tree, and
  the two files each define the type `git_buf_text_stats`.

### Class D, the tree builds and the registered suite cannot pass on it
(8 cases)

- `libgit2-history-0030` and `-0031` (2017): the build defines no test
  entry the command selects. On both the suite printed "No tests were
  found!!!".
- `libgit2-history-0023` — `0a7c00be7f`: the tree's own `invasive` entry
  selects the suite `core::ftruncate`, and the tree has that test under
  `tests/util/`. The entry stops before running a test: "No suite matching
  'core::ftruncate' found."
- `libgit2-history-0024`, `-0026`, `-0027` and `-0028`: the test
  `refs::revparse::date` asks what `HEAD@{10 years ago}` names in a reflog
  whose entries are dated 2012, and expects the answer it had while ten
  years reached back before them. The repository removed the assertion in
  `bdab22384`, after these four merges.
- `libgit2-history-0025`: the same test, and two blame tests that blame
  the repository's own `include/git2.h` at an old commit and ask for
  objects that the repository of the built tree does not hold.

The eight would run again under a command that invokes clar's test binary
itself, as the tree's own CMake file does, with that one test left out. On
a tree of `libgit2-history-0027` such a command was tried and passed. It
prints clar's own output, which has no summary line to read a green run
from, so the command stays as registered.

## Class C — no repository to build or test in (100 cases)

The whole `zenodo-hdiff` family. Each case record carries one isolated
conflict hunk from a single Zenodo dataset (record 3751038) and nothing
else: no merge sha, no conflict path, no source repository. The tree a
trial materializes for one is the single file the record names. There is
no build and no test suite to run, so no resolution of one can ever be
verified against the repository it came from, and under the verdict law
none can be graded. Checked 2026-11-25 over all 100 records: every
`merge_sha` and `conflict_path` is empty. Excluded under the user's rule
that a case which cannot work is not in the corpus.

`zenodo-hdiff-0055` is no longer in the corpus: its conflict was a version
line on each side, and a conflict of version lines alone is not extracted.
Its id stays in the list, so a request for it by name is still refused here.

On 2026-11-26 the family's other 99 case files and the clone of the Zenodo
dataset left the local corpus under the same rule; their ids stay in the
list as refusals.

## laravel-history: the 221 of its 246 that do not pass

(2026-11-26.) Every case of one merge commit shares one tree: the harness
builds it from the merge commit, and a case differs only in which of the
merge's conflicted files it holds. So one case of each of the family's 97
merge commits was given the registered suite, and what happened to it holds
for every case of that merge. Three merges pass, 25 cases:
`laravel-history-0001` through `-0006`, `-0024` through `-0032`, and `-0033`
through `-0042`. The other 94 do not.

For 21 of those 94 the tree the harness builds is not the merge commit's
own: it keeps files that the merge removed. On each of those 21 the suite
was run on the merge commit's own tree as well, and failed there too, so
none of them is a case the materialization loses. Every cause below was read
from the suite's own output on the tree.

### The merge commit's own tree is red (class A) — 28 cases

No resolution of one conflicted file makes these pass: what fails is in the
merge commit itself, and the repository repaired it in a later commit.

- `laravel-history-0007` through `-0023` (merge `62677baa74`, 2026-11-17):
  three `TrustProxiesTest` tests and two `RoutingUrlGeneratorTest` tests
  expect what the merge's own middleware and URL generator do not do. Both
  tests were fixed the same day (`33970768a2`, `d04c5abf07`): `-0007` (17) —
  17 cases.
- `laravel-history-0070` through `-0075` (merge `279c5e709c`, 2026-06-08):
  the merge left `src/Illuminate/Queue/Worker.php` with a property that has
  no name, and PHP stops on the file before a test runs. The next commit on
  the file restored it (`4f91e08bd4`): `-0070` (6) — 6 cases.
- `laravel-history-0175` through `-0177` (merge `8bd7a9b02b`, 2024-08-06):
  `ValidatedInput::exists()` is declared twice in one file, once from each
  side. The next commit on the file left one (`3be925ccd3`): `-0175` (3) — 3
  cases.
- `laravel-history-0237` and `-0238` (merge `ab1536aa23`, 2022-10-28):
  `RoutingRouteTest::testRouteFlushController()` is declared twice: `-0237`
  (2) — 2 cases.

### Today's packages, on a tree written for those of its own time (class D) — 161 cases

The repository commits no lock file: composer resolves each tree against the
registry on the day of the run, and what these trees get is newer than what
they were written against.

The test harness is `orchestra/testbench-core`. Today's release of it calls
into the framework what these trees do not have (90 cases):
  - `FormRequest::flushState()`: `-0081`, `-0082`, `-0083`, `-0084`, `-0085`
    (3), `-0119` — 8 cases.
  - `JsonResource::flushState()`: `-0107`, `-0112` (5), `-0120` (5) — 11
    cases.
  - `Factory::flushState()`: `-0158` (13), `-0173`, `-0174`, `-0178` (2),
    `-0180` (2), `-0182`, `-0183`, `-0184` (4), `-0188`, `-0189`, `-0190`
    (2), `-0192`, `-0193` — 31 cases.
  - `Markdown::flushState()`: `-0126` (4) — 4 cases.
  - `ServiceProvider::defaultProviders()`: `-0226`, `-0228` (3) — 4 cases.
  - the class `Illuminate\Support\EncodedHtmlString`: `-0125`, `-0143`,
    `-0144`, `-0145` (4), `-0149`, `-0150` (2), `-0152`, `-0153`, `-0154`
    (4), `-0171` — 17 cases.
  - the class `Illuminate\Foundation\Configuration\ApplicationBuilder`:
    `-0205` (2), `-0208`, `-0209`, `-0213`, `-0214`, `-0215` (2), `-0217`,
    `-0218` (2), `-0221`, `-0224` (2), `-0227` — 15 cases.

- Today's Symfony console has another signature for `interact()`. The tree's
  `Illuminate\Console\Command` is declared against the old one, and PHP
  stops when the class is loaded, before a test runs: `-0088` (3), `-0091`
  (2), `-0093` (9), `-0102` (3), `-0105`, `-0106`, `-0108` (3), `-0111`,
  `-0117`, `-0118` — 25 cases.
- The `laravel/serializable-closure` these trees get today will not
  serialize a closure without a secret key, and these trees never set one;
  the concurrency tests fail: `-0048` (2), `-0050` (6), `-0056` (4), `-0060`
  (10), `-0076` (3), `-0079` (2) — 27 cases.
- Today's test harness gives the application the URL `localhost:8000`, and
  the `about` command's test of these trees expects `localhost`. The
  repository later made the test set the URL itself (`f147e7ebe6`): `-0043`
  (2), `-0045`, `-0046` (2) — 5 cases.
- Today's PHPUnit no longer makes its `Constraint` readonly. These trees'
  `HasInDatabase` is a readonly class that extends it, and PHP stops when
  the class is loaded: `-0194` (2), `-0196`, `-0197` — 4 cases.
- `laravel-history-0130` through `-0132` (merge `dcca93aa89`, 2025-03-24, a
  release branch of Laravel 10): five tests fail on today's packages, three
  of them `HttpRequestTest` cases on a content type that carries
  `charset=utf-8`: `-0130` (3) — 3 cases.
- `laravel-history-0210` through `-0212`: composer cannot install the tree.
  No release of `symfony/psr-http-message-bridge` 2.x fits PHP 8.5 together
  with the Symfony versions it requires: `-0210` (3) — 3 cases.
- `laravel-history-0172`: composer cannot install the tree. It names
  `laravel/prompts` on the branch `dev-l12`, which the registry no longer
  has: `-0172` — 1 case.
- `laravel-history-0200` through `-0202` (merge `b40fdcdd40`, 2023-12-13).
  On the tree the harness builds, PHP stops before a test runs on
  `RedisQueueIntegrationTestJob`, which is declared in two files: the tree
  keeps `tests/Queue/RedisQueueIntegrationTest.php`, which the merge
  removed, beside the file that replaced it. On the merge commit's own tree
  the suite runs and fails on today's packages, as the trees around it do:
  `-0200` (3) — 3 cases.

### PHP 8.5 on code written for older PHP (class D) — 32 cases

PHP 8.4 deprecated a parameter that is nullable only by default, and a
`str_getcsv()` call that leaves `$escape` out. The tests of these trees turn
the deprecation into an error.

- `Validator::safe()` declares such a parameter: `-0231`, `-0232`, `-0233`,
  `-0234` (2), `-0236`, `-0239` (2), `-0241`, `-0242`, `-0243`, `-0244` (2),
  `-0246` — 14 cases.
- `FormatsMessages::replaceIndexOrPositionPlaceholder()` declares one:
  `-0133` (10) — 10 cases.
- the validator calls `str_getcsv()` without `$escape`: `-0198` (2), `-0203`
  (2), `-0207`, `-0220`, `-0222`, `-0223` — 8 cases.

## flask-history: the 72 of its 74 that do not pass

(2026-11-26.) Every case of one merge commit shares one tree, so one case of
each of the family's 51 merge commits was given its suite, and what happened
to it holds for every case of that merge. Two pass, 2 cases:
`flask-history-0001` (merge `258d68b6ff`, 2026-04-05) and
`flask-history-0005` (merge `5880befcd2`, 2026-01-24). The other 49 merges
do not.

The registered suite installs the tree from its own lock file (`uv sync
--frozen`). Only the three newest merges have one; the next, of 2025-03-30,
does not. Each of the other 48 trees was given the command that fits it
instead: a virtual environment on the system's Python 3.14, the tree
installed editable with its own `requirements/tests.txt` where it has one
and with pytest alone where it has none, then pytest on `tests/`; on the
trees that keep their tests behind `run-tests.py` or in
`tests/flask_tests.py`, that. None passes.

### The merge commit's own tree is red (class A) — 3 cases

- `-0002` (3), 3 cases: `flask-history-0002` through `-0004` (merge
  `daca74d93a`, 2026-02-18, the 3.1.3 release merged into main): no session
  is opened when a request context is pushed, and
  `SecureCookieSessionInterface.save_session` stops on `None`. The merge
  commit's own tree fails as the tree the harness builds does. The next
  commit restored it (`a411a243`, 2026-02-19, `src/flask/ctx.py`).

### Today's Python and packages, on a tree of its own time (class D) — 69 cases

These trees pin their test tooling and not what Flask itself runs on:
Werkzeug, Jinja2 and click are named with a lower bound alone. So each
result below was read from the tree's own suite under the Python and the
packages of the day of the run.

- `-0006`, `-0007`, 2 cases: the suite runs, and
  `tests/test_reqctx.py::test_bad_environ_raises_bad_request` fails: a
  request whose `Host` holds a non-printable character is answered 404 where
  the test expects 400. On `-0007` three `tests/test_instance_config.py`
  tests also error on `pkgutil.get_loader`, which Python 3.14 removed.
- `-0008`, 1 case: the suite runs: the same `test_reqctx.py` test fails,
  three `tests/test_cli.py` tests fail on `CliRunner(mix_stderr=...)`, which
  today's click no longer takes, and three `tests/test_instance_config.py`
  tests error on `pkgutil.get_loader`.
- `-0010`, `-0012`, `-0017` (2), `-0019` (3), `-0023` (3), 10 cases: the
  tree's own pinned pytest still reads `ast.Str`, which Python 3.14 removed:
  the suite does not start.
- `-0032` (2), `-0034`, `-0035` (2), `-0037`, 6 cases: the tree's own pinned
  greenlet does not compile against the headers of Python 3.14, so nothing
  is installed.
- `-0039`, `-0040`, `-0042`, `-0043`, `-0044`, `-0045` (3), `-0048`, `-0049`
  (2), `-0051` (3), `-0055` (3), `-0058`, `-0059`, `-0064` (3), `-0068`,
  `-0069` (2), `-0071` (3), `-0074`, `-0075`, `-0076`, `-0078`, `-0079`,
  `-0080`, `-0083`, `-0085`, `-0086`, `-0087`, `-0089`, `-0090` (2), 41
  cases: the tree imports `escape` or `Markup` from `jinja2`, which today's
  release no longer has: the suite stops at that import.
- `-0084`, 1 case: today's pytest no longer reads the `[pytest]` section the
  tree's `setup.cfg` holds.
- `-0092`, 1 case: `setup.py` is Python 2 code, and today's build tools stop
  on its `print` statement.
- `-0095`, `-0096` (2), `-0098`, `-0099`, `-0100`, `-0101`, 7 cases: the
  tree imports `abort`, `redirect` or `LocalStack` from `werkzeug`, which
  today's release no longer has.

Under the Python that each tree's own `tox.ini` names as its newest, the
2025 and 2024 trees still fail that one test and the 2023 tree those four;
the 2022 and 2021 trees then stop at `from werkzeug.urls import url_quote`
or on today's Werkzeug's missing `BaseResponse`. What these trees lack is
the packages of their own date, which they do not record.

## jsonc-history: the 3 of its 17 that do not pass

(2026-11-26.) Every case of one merge commit shares one tree, so one case of
each of the family's 9 merge commits was given the registered suite. Six
pass, 14 cases: `jsonc-history-0001` through `-0007` on the two cmake trees,
and `-0010` through `-0016` on four autotools trees, under the tree's own
`make check` with valgrind. The other three merges do not, each for a reason
in its own tree.

The trees of 2012 to 2016 build with `-Werror`, and today's gcc warns where
their compilers were silent, so none of them built here before 2026-11-26.
They build under a flag that comes last on make's command line
(`C_AUTOTOOLS_BUILD_COMMANDS` in `corpus/_realworld_build.py`), which is how
the four that pass were measured.

### The merge commit's own tree is red (class A) — 3 cases

- `jsonc-history-0008` (merge `61cd433131`, 2016-08-13) and
  `jsonc-history-0009` (merge `f3db59d990`, 2016-08-09): 14 of the suite's
  15 tests pass. `test_util_file` fails under valgrind: the merge's own test
  program exits without freeing the object it parsed, and the tree's test
  script counts any valgrind error as a failure. The repository's CI of the
  time ran `make check` only after a successful build, on a machine without
  valgrind. The file was fixed a week later (`0fcf1d1`, 2016-08-20) — 2
  cases.
- `jsonc-history-0017` (merge `c2d3ccf3af`, 2012-07-29): the merge renamed
  the library and not the tests. Its top-level `Makefile.am` builds
  `libjson-c.la`; its `tests/Makefile.am` still needs `libjson.la`, and
  `make check` stops with no rule to make it. The tests caught up in
  `b1d61d1` (2012-12-18) — 1 case.

## fmt-history: the one of its six that do not pass

(2026-11-26.) Every case of one merge commit shares one tree, so one case of
each of the family's 4 merge commits was given the registered suite. Three
pass, 5 cases: `fmt-history-0001`, `fmt-history-0002`, and `fmt-history-0004`
through `-0006`.

### Today's libstdc++, on a tree of its own time (class D) — 1 case

- `fmt-history-0003` (merge `b3cc9c0567`, 2019-04-28): the tree keeps an
  experimental `<format>` written against a 2017 draft of the C++20 text, and
  its test target builds as C++17. Against the libstdc++ of GCC 15 the
  header's `format_arg_store::args` has incomplete type, the test does not
  compile, and the suite is not built. The repository moved the header into
  its tests and switched that test off by default a few weeks later
  (`25b72fc4`, 2019-05-15; `bb254d14`, 2019-05-27).

## clap-history: the 13 of its 19 that do not pass

(2026-11-26.) One case of each of the family's 9 merge commits was given the
registered suite, cargo test over the workspace. Three pass, 6 cases:
`clap-history-0002` through `-0007`.

### The merge commit's own tree is red (class A) — 1 case

- `clap-history-0008` (merge `27441329f`, 2020-07-09): the merge took
  `get_subcommands` returning an iterator from one parent and kept the other
  parent's code that calls `.iter()` on it and uses a macro the merge no
  longer defines. The library does not compile on any compiler. The
  repository repaired it the same day (`0a266f8c8`, "fix: merge related
  issues").

### Today's rustc and crates, on trees of their own time (class D) — 12 cases

None of the trees below but the newest carries a lock file, so cargo resolves
their dependencies on the day of the run.

- `clap-history-0001` (merge `800d7cb8ad`, 2024-05-14): the tree's own lock
  pins `time 0.3.25`, which does not compile on today's rustc, 1.92
  (`error[E0282]` in its `format_description/parse/mod.rs`).
- `clap-history-0009` through `clap-history-0013` (merge `0de9e07412`,
  2018-11-13): the library and 32 test binaries pass; of the doctests 293
  pass and one does not compile. The `crate_authors!` example dereferences a
  raw pointer to a static and takes a reference to it, which rustc denies by
  default today (`dangerous_implicit_autorefs`).
- `clap-history-0014` through `clap-history-0017` (merge `f4e19a319`,
  2018-08-04): the `app_settings` test binary exits with status 1 on clap's
  own error, "Found argument 'test' which wasn't expected", in a test that
  expects a positional built from a usage string (`Arg::from("[opt]...
  'some pos'")`) to take that value; the binary reports no result. The merge
  sits among work-in-progress commits of a refactor, and a week later the
  repository committed "Fixed positionals tests" (`632f74557`, 2018-08-11).
  Whether the era's toolchain passed it was not measured.
- `clap-history-0018` (merge `2acd9b23f5`, 2017-10-07) and
  `clap-history-0019` (merge `0d503504d2`, 2016-09-05): the `syntex` crates
  these trees take derive with `RustcEncodable` and `RustcDecodable`, which
  rustc no longer has.

## axum-history: the 6 of its 17 that do not pass

(2026-11-26.) One case of each of the family's 6 merge commits was given the
registered suite, cargo test over the workspace with its examples. Two pass,
11 cases: `axum-history-0002`, `-0004`, `-0005`, `-0011`, `-0013`, and
`-0019` through `-0022`, `-0025`, `-0026`. Three of those merges
(`b1ef45469b`, `68320009fb`, `f791ec3879`) need PostgreSQL's client library
for the workspace's `example-diesel-postgres`: with `libpq-dev` installed,
each runs all of its test binaries green.

### Today's crates, on a tree of its own time (class D) — 6 cases

- `axum-history-0029` (merge `17016d6dd6`, 2024-11-16) and
  `axum-history-0032` through `axum-history-0036` (merge `dee0985dfb`,
  2024-11-14): the trees carry no lock file. One example of the workspace
  asks for `axum-server 0.6`, and that crate does not compile against
  today's `hyper` 1.13: the trait bound `...::BodyData: Buf` is not
  satisfied in its `server.rs`.

## sqlite-history: the 63 of its 133 that do not pass

(2026-11-26.) One case of each of the family's 106 merge commits was
built and given the suite its tree offers, through the harness's own
materialization: the quick test target on the 54 trees that have one
(the trees of 2015-06-10 on), the tree's own `make test` on the 52 that
do not. 57 merges pass, 70 cases. Every case of one merge shares its
tree, so what held for the case measured holds for the others of its
merge. The rest are excluded, in four groups.

The tree a trial builds for a case is the state a rebase stops in: the
first parent's tree with the other side's changes to every file but the
conflict's. A case is dead when nothing written in the one conflicted
file can make that state compile or pass. Where the two trees differ,
the merge commit's own tree was built here as well, to tell the first
two groups from the third. Where they are equal outside the harness's
own `tool/lemon.c` and the test files, what the harness's tree did is
the merge commit's own result. A suite that fails here is recorded as
red; what it did on the machine it was written for was not measured.

### Class A, the merge commit's own tree does not build (12 cases)

- `sqlite-history-0062` through `-0066`: five conflict files of one
  merge, `bec2476afc` (2015-08-13). The test binary does not link:
  `init_all` in `src/tclsqlite.c` calls `Sqlitetest_cursorhint_Init`,
  which no object defines. It does not on the merge commit's own tree
  either. — 5 cases.

- `sqlite-history-0085` (merge `0a99e9fb01`, 2014-12-08), `-0086` and
  `-0087` (two conflict files of `841ed2b0f2`, 2014-11-21), `-0094` and
  `-0095` (`1af32e83ca` and `d4a80e6742`, both 2014-09-15):
  `src/tclsqlite.c` calls `SqliteOta_Init`, and the tree has no
  `src/test_ota.c`. Neither of its makefiles names one. — 5 cases.

- `sqlite-history-0069` (merge `167fd757f0`, 2015-06-02) and `-0084`
  (merge `37db72f1f7`, 2015-01-01): the step that assembles `sqlite3.c`
  cannot open `tsrc/fts5_varint.c` and `tsrc/fts5_aux.c`. — 2 cases.

### Class A, the merge commit's own tree is red (34 cases)

- `sqlite-history-0019` (merge `85f93850f7`, 2022-05-02): 34 of 252951
  tests fail, `join9-1.910` through `join9-5.950` and `selectD-1.3`,
  `-1.4`, `-2.3`, `-2.4`: the join returns one column more in each row
  than the tests expect. — 1 case.

- `sqlite-history-0022` (merge `41db500274`, 2022-04-18): 5 of 252058
  tests fail, `join9-1.700` through `join9-5.700`: the join returns one
  row more than the tests expect. — 1 case.

- `sqlite-history-0024` (merge `a7f82d9f47`, 2020-07-13): 14 of 249359
  tests fail, `upfrom1-1.2.2`, `upfrom1-1.2.6` and twelve of `upfrom2`:
  `UPDATE ... FROM` leaves a rowid table unchanged. — 1 case.

- `sqlite-history-0035` (merge `5db90714aa`, 2018-09-20), `-0036` (merge
  `356afab163`, 2018-08-14) and `-0037` (merge `72238130d0`,
  2018-08-14): `btree02-110` fails on all three (on `-0035`: 27 is
  expected and 20 comes back). `-0036` fails `swarmvtab3-3.2.2` as well,
  which expects 0 to 9 and gets 36 where 6 should be. — 3 cases.

- `sqlite-history-0039` (merge `908cc6207f`, 2017-12-27): `capi2-3.7`:
  the column of `select 5/0` is named `5/`. — 1 case.

- `sqlite-history-0040` (merge `3d9c7c3a4f`, 2017-11-29): on the merge
  commit's own tree 1 of 143065 tests fails, `expert1-2.14`: the expert
  suggests no index where the test expects one. — 1 case.

- `sqlite-history-0048` (merge `85a18faff9`, 2016-03-09): 16 of 134247
  tests fail on both trees, `shell1-1.1.1`, `shell1-1.1.1b` and
  `shell6-1.1` through `shell6-10.1`: the shell finds no table. — 1
  case.

- `sqlite-history-0117` and `-0118`: two conflict files of one merge,
  `5671ef69ec` (2014-02-11). The harness's tree does not compile:
  `ext/session/sqlite3session.c` reads `pVal->type`, which that tree's
  `struct Mem` no longer has. The merge commit's own tree builds, and
  `make test` reports 2 failures in 137395 tests there, `hook-7.5.2.1`  # endpoint-guard: allow
  and `hook-7.5.2.2`. — 2 cases.  # endpoint-guard: allow

- `sqlite-history-0071` (merge `893ca50d0f`, 2015-05-22): `make test`
  stops in its fuzzer step: `fuzzershell` cannot open its in-memory
  database on the first case and aborts. — 1 case.

- `sqlite-history-0073` and `-0074`: two conflict files of one merge,
  `2bbb62ce0b` (2015-05-14). 4 of 139885 tests fail, `whereK-1.1.2`,
  `whereK-1.3.1`, `whereK-1.3.2` and `whereK-1.5.1`: where each test
  expects a scan of a table, the planner searches it through an index or
  its primary key. — 2 cases.

- `sqlite-history-0096` (merge `18c8b58033`, 2014-09-01) and `-0103`
  (merge `fad4208f2f`, 2014-07-24): 1 of 137656 and of 137669 tests
  fails, `shell5-3.2`: in `.mode ascii` the shell prints one row
  separator where the test expects two. — 2 cases.

- `sqlite-history-0104` (merge `6614181610`, 2014-06-30) and `-0108`
  (merge `fb0d6e56d6`, 2014-05-02): 1 of 137468 and of 137263 tests
  fails, `memsubsys1-3.1.4`: the page-cache overflow high-water mark is
  16 bytes off what the test expects, above on the first tree and below
  on the second. — 2 cases.

- `sqlite-history-0110` (merge `5c2b314222`, 2014-03-25) and `-0113`
  with `-0114` (two conflict files of `0503cf491f`, 2014-03-05):
  `corruptI-1.2` finds nothing wrong with the database file the test
  corrupts, 1 of 137177 tests on `-0110`. `-0113` and `-0114` fail
  `hook-7.5.2.1` and `hook-7.5.2.2` as well, 3 of 137440. — 3 cases.  # endpoint-guard: allow

- `sqlite-history-0115` and `-0116` (two conflict files of `7826a9b83f`,
  2014-03-04), `-0119` (merge `d9e3c267b4`, 2013-12-24), `-0120` (merge
  `5b8d1ab454`, 2013-11-27), `-0121` (merge `1b2ee4fe1a`, 2013-11-26),
  `-0122` through `-0124` (three conflict files of `cbf1b8ef7d`,
  2013-11-11), `-0127` (merge `5f9742e0ff`, 2013-08-29), `-0129` (merge
  `32683532f0`, 2013-08-22), `-0130` (merge `6f855952d0`, 2013-07-11),
  `-0132` (merge `888e16e7c5`, 2013-07-09) and `-0133` (merge
  `ec7ecb8c9a`, 2013-05-03): 2 of 133627 to 137433 tests fail in each,
  `hook-7.5.2.1` and `hook-7.5.2.2`. The pre-update hook reports NULL  # endpoint-guard: allow
  for a column that `ALTER TABLE` added with a default other than NULL,
  the limitation `test/hook.test` names right above the two tests. On
  the three merges whose tree the harness changes (`-0115`, `-0120`,
  `-0133`) the merge commits' own trees fail the same two. The tree's
  `Makefile.in` turns the hook on and its `main.mk` does not; a build
  through that makefile was not tried. `-0122` with its two siblings
  fails `session9-4.2.2` and `session9-4.3.2` as well, 4 of 136569: the
  constraint errors carry another message than the tests expect. `-0129`
  fails `memsubsys1-3.1.4` as well, 3 of 134362. — 13 cases.

### Class B, the merge commit's tree passes and the harness's does not (12 cases)

- `sqlite-history-0003` and `-0004`: two conflict files of one merge,
  `aa54d7a0ca` (2025-07-02). The tree a trial builds differs from the
  merge commit's in `src/where.c` and `src/wherecode.c`; 13 of 330366
  tests fail there (`eqp-3.3.3`, eight `existsexpr-*`, three
  `existsexpr2-*` and `notnull2-1.5.2.1`), and none on the merge  # endpoint-guard: allow
  commit's own tree. — 2 cases.

- `sqlite-history-0011` (merge `a4cf38ca9b`, 2023-11-08):
  `src/sqliteInt.h` differs. The harness's tree does not compile:
  `JFUNCTION` is passed 7 arguments and takes 6. The merge commit's own
  tree passes 281882 tests. — 1 case.

- `sqlite-history-0015` (merge `ff96718b52`, 2023-07-06): the harness's
  tree keeps 33 files the merge removed, the `ext/fts1/` sources and
  `config.h.in` among them, and 36 test files with them; its suite stops
  at `test/fts1a.test`, one of those. The merge commit's own tree passes
  256567 tests. — 1 case.

- `sqlite-history-0030` through `-0032`: three conflict files of one
  merge, `007ba6457e` (2019-08-20). The harness's tree keeps
  `test/analyzeA.test`, `test/analyzeB.test` and `test/wild001.test`,
  which the merge removed, and its suite stops at `test/analyzeA.test`.
  The merge commit's own tree passes 247837 tests. — 3 cases.

- `sqlite-history-0045` (merge `083aefc732`, 2016-09-05):
  `src/sqliteInt.h` and `src/whereexpr.c` differ. The harness's tree
  does not link: `sqlite3ExprCheckComparison` is undefined. The merge
  commit's own tree passes 139008 tests. — 1 case.

- `sqlite-history-0054` (merge `1bb15fc973`, 2015-12-02):
  `src/vdbeapi.c` differs. The harness's tree does not compile:
  `VdbeCursor` has no member `pCursor`. The merge commit's own tree
  passes 137175 tests. — 1 case.

- `sqlite-history-0078` (merge `4bb8cb0927`, 2015-02-04): `src/pragma.h`
  differs. `pragma-23.2b` fails on the harness's tree, 1 of 139596
  tests. The merge commit's own tree passes `make test`, 139600 tests. —
  1 case.

- `sqlite-history-0112` (merge `c625ba7f4f`, 2014-03-13): the harness's
  tree keeps nine files the merge removed, `src/test_fuzzer.c` and
  `src/test_spellfix.c` among them, and `corruptI-1.2` fails there, 1 of
  136983 tests. The merge commit's own tree passes `make test`, 136985
  tests. — 1 case.

- `sqlite-history-0126` (merge `a4c3c87e3d`, 2013-09-12): `src/where.c`
  differs. The harness's tree does not compile: `EP_Hint` is undeclared.
  The merge commit's own tree passes `make test`, 134185 tests. — 1
  case.

### Class D, the registered build cannot serve the tree (5 cases)

- `sqlite-history-0075` (merge `2c32ed7a58`, 2015-03-31): the test
  binary does not link under configure and make: `src/test1.c` calls
  `sqlite3ErrName`, which the library defines only in a debug and test
  build. — 1 case.

- `sqlite-history-0088` (merge `04e8a58669`, 2014-11-18) and `-0089`
  (merge `64b600ff13`, the same day): the test binary does not link
  under configure and make: `src/tclsqlite.c` calls
  `Sqlitetest_blob_Init`, the tree has `src/test_blob.c`, and its
  `Makefile.in` names no such file. Its `main.mk` does; a build through
  that makefile was not tried. — 2 cases.

- `sqlite-history-0001` (merge `bd13573a96`, 2026-04-30): the tree's
  runner builds each test configuration in a directory of its own and
  configures it with Tcl's install directory, as the running tclsh
  reports it. This machine has no `tclConfig.sh` there: the Tcl runtime
  is installed and its development files are not. All eight builds stop
  at configure before a test run. — 1 case.

- `sqlite-history-0109` (merge `2f17001521`, 2014-03-28): today's gcc
  takes a tagged-pointer assignment in `sqlite3VdbeSorterWrite` for an
  error. With that one diagnostic demoted the tree builds, and `make
  test` then dies with a segmentation fault in `index5-1.2`. — 1 case.

The third group would run again if the materialization took the merge's
version of a file that both sides changed and dropped the files a merge
removed. The thirteen cases of the second group that fail the two hook
tests, and the two of the fourth group whose `Makefile.in` lags behind
its `main.mk`, would be measured again under a build through `main.mk`.
The 2026 tree would run again with Tcl's development files installed
(`tcl8.6-dev` on this machine).

## guzzle-history: the 120 of its 418 that do not pass

(2026-11-26.) Every case of one merge commit shares one tree: the
harness builds it from the merge commit, and a case differs only in
which of the merge's conflicted files it holds. So one case of each of
the family's 120 merge commits was given the registered suite, and what
happened to it holds for every case of that merge. 78 merges pass, 298
cases. The other 42 do not, in four groups.

The tree a trial builds for a case is the state a rebase stops in: the
first parent's tree with the other side's changes to every file but the
conflict's. A case is dead when nothing written in the one conflicted
file can make that state compile or pass. Where the two trees differ,
the merge commit's own tree was given the suite as well, to tell the
first group from the others.

### Class B, the merge commit's tree passes and the harness's does not (30 cases)

- `guzzle-history-0029` through `-0033` (merge `0d96a2cd5d`,
  2026-07-12): the harness's tree differs in two test files; its
  `tests/Handler/CurlVersionTest.php` declares
  `testSupportsShareConnectionCachesUsesMinimumVersion()` twice, and PHP
  stops before a test runs — 5 cases.

- `guzzle-history-0113` through `-0115` (merge `bf7f4160e6`,
  2026-07-06): `src/Handler/CurlVersion.php` differs; the harness's file
  declares `supportsSocksProxyCredentialAwareConnectionReuse()` twice —
  3 cases.

- `guzzle-history-0151` (merge `eb5105f909`, 2026-07-03):
  `src/Handler/EasyHandle.php` differs; the harness's file declares its
  `$trailers` property twice — 1 case.

- `guzzle-history-0181` (merge `3916bfca47`, 2026-06-23):
  `src/Handler/Proxy.php` differs; two `ProxyTest` tests call
  `CurlVersion::supportsTls12()`, which the harness's tree does not have
  — 1 case.

- `guzzle-history-0242` through `-0244` (merge `1338b4d888`,
  2026-06-08): `src/Handler/CurlFactory.php` differs; the harness's file
  declares `requiresFreshConnectionForAuthenticatedProxy()` twice — 3
  cases.

- `guzzle-history-0303` through `-0316` (merge `1655ff48d2`,
  2026-05-27): the harness's tree keeps `src/Handler/CurlShare.php` and
  carries another `src/TransportSharing.php`; its bootstrap stops on
  `GuzzleHttp\TransportSharing::PERSISTENT_REQUIRE`, which is undefined
  — 14 cases.

- `guzzle-history-0322` and `-0323` (merge `71b937ad36`, 2026-05-27):
  `src/ClientInterface.php` and `src/ClientTrait.php` differ;
  `ClientTest::testRejectsInvalidRequestOptionTypes`, with data set
  `version`, expects an exception the harness's client does not throw —
  2 cases.

- `guzzle-history-0327` (merge `a45842a479`, 2026-05-27):
  `src/Exception/NetworkException.php` and `NetworkTimeoutException.php`
  differ; two tests get a TypeError, an int passed to
  `NetworkException::__construct()` where a request is due — 1 case.

### The merge commit's own tree is red (class A) — 7 cases

- `guzzle-history-0325` and `-0326` (merge `95e4d1c89a`, 2026-05-27):
  `NetworkExceptionTest::testHasRequest` instantiates the abstract class
  `GuzzleHttp\Exception\NetworkException` — 2 cases.

- `guzzle-history-0328` (merge `e954263d6e`, 2026-05-26) and `-0329`
  through `-0332` (merge `a968ac15f9`, 2026-05-26):
  `GuzzleHttp\Test\UtilsTest::testNormalizeProtocolsRejectsUppercaseProtocols`
  expects `GuzzleHttp\Exception\InvalidArgumentException::class` from a
  file that imports nothing of that name, so PHP reads the name under
  the test's own namespace, where no such class is — 5 cases.

The repository commits no lock file: composer resolves each tree against
the registry on the day of the run. These trees take `guzzlehttp/psr7`,
`guzzlehttp/promises` and `guzzlehttp/test-server` at a dev branch or at
the latest release of a line, and what they get now is later than what
they were written against. Three things in today's packages break them,
named below as:
  - the two obfuscation tests:
    `RequestExceptionTest::testObfuscateUrlWithUsername` and
    `testObfuscateUrlWithUsernameAndPassword` expect the user name kept
    in the message, and `RequestException::create()` hands the URI to
    psr7's `Utils::redactUserInfo()`, which redacts the user now;
  - the three protocol version tests: `testRejectsEmptyProtocolVersion`
    in the stream handler and curl factory tests and
    `testRejectsEmptyRequestProtocolVersion` in the client test build a
    request with an empty protocol version, and today's psr7 refuses it
    in its constructor before the tree's own check runs;
  - `PoolTest::testValidatesIterable`: today's promises take no string
    in `Create::iterFor()`.

### Today's dev packages, on the trees of May 2026 (class D) — 43 cases

- `guzzle-history-0337` (merge `14e1cfcd50`, 2026-05-24), `-0338`
  through `-0348` (merge `51331e3163`, 2026-05-23), `-0349` (merge
  `fca979dd0a`), `-0350` (merge `4d7d5845ee`) and `-0351` with `-0352`
  (merge `d188031805`, the last three of 2026-05-22): the two
  obfuscation tests. On `-0337` and `-0338` the merge commits' own trees
  fail them too — 16 cases.

- `guzzle-history-0353` and `-0354` (merge `907315ab3b`, 2026-05-21),
  `-0355` through `-0361` (merge `d9376957e8`, 2026-05-21) and `-0362`
  through `-0368` (merge `873c410467`, 2026-05-20): the two obfuscation
  tests and the three protocol version tests. `-0353` also fails
  `CurlMultiHandlerTest::testUsesTimeoutEnvironmentVariables`, 1 for 3;
  `-0362` also fails `PoolTest::testValidatesIterable`. — 16 cases.

- `guzzle-history-0369` and `-0370` (merge `62f7a557b0`, 2026-05-20):
  the two obfuscation tests, `PoolTest::testValidatesIterable`, and the
  three tests `testEmptyProtocolVersionDefaultsToHttp11`, which build a
  request with an empty protocol version and find psr7's refusal instead
  of the tree's default — 2 cases.

- `guzzle-history-0371` (merge `d62c9d6951`), `-0374` (merge
  `fff8d149c7`) and `-0375` (merge `a4366ec6d5`, all 2026-05-20): the
  two obfuscation tests and `PoolTest::testValidatesIterable`. — 3
  cases.

- `guzzle-history-0372` and `-0373` (merge `1b7b0e4f4e`) and `-0376`
  with `-0377` (merge `a4490589c8`, both 2026-05-20): eighteen tests
  error on `Invalid host: "127.0.0.1:8126"`, which the psr7 they resolve
  now throws for the test server's client — 4 cases.

- `guzzle-history-0378` (merge `c09cc4cd62`, 2026-05-19): 92 errors and
  8 failures. The errors are psr7's `Header value must be a string or
  array of strings but int provided` (51) and its
  `Utils::modifyRequest() change `set_headers.Content-Length` must be
  string|non-empty-array` (40), and one TypeError from promises'
  `Create::iterFor()`. Six `StreamHandlerTest` tests expect the tree's
  own exceptions and get psr7's first; the two obfuscation tests fail —
  1 case.

- `guzzle-history-0379` (merge `12ceb1e099`, 2026-05-19): composer
  resolves nothing. The `guzzlehttp/test-server ^0.3.2` the tree asks
  for now requires `guzzlehttp/guzzle ^7.10`, and the root package is
  8.x-dev — 1 case.

The suite's command names the root package's major version after a
constant in `src/ClientInterface.php`. Thirteen of these trees are older
than that constant, and on them the command stopped at composer's
`Invalid version string ".x-dev"`. Each was then run with the version
named after what the tree calls itself; what composer said is recorded
below.

### Today's PHP and composer, on the trees of 2012 to 2020 (class D) — 40 cases

- `guzzle-history-0380` through `-0384` (merge `7953b1d64a`,
  2020-05-23), `-0385` and `-0386` (merge `70bdcbd55f`, 2019-12-21) and
  `-0387` (merge `ed78a6e779`, 2019-12-18): composer resolves nothing.
  The tree asks for `php ^7.2.5` and this machine runs 8.5.8; every
  `guzzlehttp/psr7` 1.x is under a security advisory composer honours;
  and the `php-http/client-integration-tests dev-phpunit8` branch is
  gone — 7 cases.

- `guzzle-history-0388` (merge `a5a84c36d4`, 2019-12-18), `-0389` (merge
  `362dd6864c`, 2015-09-06), `-0390` with its two siblings (merge
  `1740bf408b`, 2015-05-19), `-0394` through `-0410` (merge
  `fa8f06609a`, 2014-10-12), `-0411` (merge `8fccc89eee`, 2014-10-05),
  `-0412` (merge `2c7cc07ba8`, 2014-07-15) and `-0413` (merge
  `9ecc4d7f93`, 2014-03-07): with the version named, composer still
  resolves nothing: every phpunit 4.x and every psr7 1.x is under a
  security advisory composer honours — 25 cases.

- `guzzle-history-0414` (merge `fdd9e4c8f3`, 2013-07-14): with the
  version named, composer refuses phpunit 3.7.*, the only version the
  tree takes — 1 case.

- `guzzle-history-0415` (merge `b2dbb49040`, 2013-01-11), `-0416` (merge
  `3f52be9e38`, 2012-11-17) and `-0417` (merge `b54c9d818c`,
  2012-11-08): with the version named, composer refuses the tree's
  repository: it is an `http://` address at
  `packages.zendframework.com`, which it will not connect to — 3 cases.

- `guzzle-history-0419` through `-0422` (merge `f2adeb0207`,
  2012-01-14): composer rejects the tree's `composer.json`: its
  `repositories` entries carry no `type` and no `url` — 4 cases.

One merge passes with a test that is not steady: on
`guzzle-history-0012` (merge `6003e9105d`, 2026-07-16)
`StreamHandlerTest::testTimeoutRejectsResponseWhenHeadersExceedDeadline`
expected a `ResponseTimeoutException` and got none once in the sweep,
and the suite passed in the three runs after it.

## libuv-history: the 35 of its 84 that do not pass

(2026-11-27.) 84 cases from 47 merge commits, 2011-12 to 2015-01. One case of
each merge was given the registered build and suite on the case's own tree:
the tree's own `autogen.sh` and configure, or its hand-written Makefile, and
the suite inside a terminal, because its `tty` test asks the terminal it has
for a size. 28 trees pass, 49 of the 84 cases. The other 35 are here, 19
merges.

One test of the family depends on the network and was measured more than once:
`tcp_close_while_connecting` opens a connection to an address that does not
answer and closes the handle while it is pending. On this machine it fails on
some runs of the trees that carry it: in five runs inside a terminal `libuv-
history-0064` passed three, and in four runs each `-0068`, `-0070` and `-0072`
three; those trees are among the ones that pass, with this said of them.


### The merge commit's tree passes and the harness's does not (class B) — 5 cases

For these cases the harness's tree is the flattened one: an intermediate
commit of the series changed the anchored path, so the case's conflict does
not reproduce through a per-commit replay, and one side's version of a file
both sides changed stays beside the other's. On the merge commit's own tree
the suite passes.

- `libuv-history-0026` (merge `7d5ac7b9cc`, 2014-04-03): the build stops in
  `include/uv.h`: `UV__EMLINK` is not declared. The harness's `include/uv-
  errno.h` is not the merge's. The merge's own tree passes in 78 s.
- `libuv-history-0030` through `libuv-history-0032` (merge `9aa48312bc`,
  2014-03-06): the same, with `UV__ENXIO`: a kept `src/unix/error.c` beside a
  `uv-errno.h` that is not the merge's. The merge's own tree passes in 77 s.
- `libuv-history-0042` (merge `140c863ff0`, 2013-12-21): the test runner does
  not link: `run_test_pipe_server_close` is undefined. The harness's
  `Makefile.am` is not the merge's. The merge's own tree passes in 74 s.

### The merge commit's own tree is red (class A) — 27 cases

On the merge commit's own tree, with the same commands, the suite fails the
same way: nothing a resolution of the conflict could change.

- `libuv-history-0027` (merge `c84796ecc2`, 2014-03-26): the harness tree's
  `test/test-spawn.c` passes the options to `uv_spawn` by value, and the
  runner does not compile. On the merge's own tree it compiles, and the suite
  fails `spawn_closed_process_io` and `tcp_close_while_connecting`.
- `libuv-history-0040` (merge `53effc3dd8`, 2014-01-22): `test/test-spawn.c`
  passes the options to `uv_spawn` by value where `uv.h` takes a pointer: the
  runner does not compile, on the merge's own tree too.
- `libuv-history-0048` (merge `17711b9053`, 2013-11-13): the test runner does
  not link: `run_test_tcp_close_accept` is undefined, on the merge's own tree
  too.
- `libuv-history-0050` through `libuv-history-0051` (merge `6149b66ccb`,
  2013-11-12): the test runner does not link: `run_test_tcp_close_accept` is
  undefined, on the merge's own tree too.
- `libuv-history-0052` through `libuv-history-0053` (merge `2bb3326c48`,
  2013-11-08): the test runner does not link: `run_test_watcher_cross_stop` is
  undefined, on the merge's own tree too.
- `libuv-history-0078` through `libuv-history-0081` (merge `5cb4197deb`,
  2012-10-25): the library does not compile: `fd` is not declared in
  `uv__process_child_init` (`src/unix/process.c:325`), on the merge's own tree
  too.
- `libuv-history-0085` through `libuv-history-0092` (merge `e2cae340a6`,
  2012-04-29): ten tests fail: `pipe_bind_error_addrinuse`, `tcp_ref2` to
  `tcp_ref5`, `udp_ref3`, `pipe_ref3` to `pipe_ref5`, and `process_ref`. The
  merge's own tree fails them too.
- `libuv-history-0094` through `libuv-history-0095` (merge `e99fba47c8`,
  2012-03-09): fourteen tests fail: those ten, and `udp_options`,
  `shutdown_close_tcp`, `shutdown_close_pipe`, and `spawn_and_kill_with_std`
  (a timeout). The merge's own tree fails them too.
- `libuv-history-0096` (merge `2ef5798c6f`, 2012-03-08): eight tests fail:
  `udp_options`, `pipe_bind_error_addrinuse`, `tcp_ref2`, `tcp_ref3`,
  `udp_ref3`, `pipe_ref3`, and two timeouts, `spawn_and_kill_with_std` and
  `process_ref`. The merge's own tree fails them too.
- `libuv-history-0097` (merge `71f6c0edb8`, 2012-01-16): seven tests fail:
  those without `udp_options`. The merge's own tree fails them too.
- `libuv-history-0098` (merge `f9edaca5bd`, 2011-12-16): three tests fail:
  `pipe_bind_error_addrinuse`, `spawn_and_kill_with_std` (a timeout) and
  `tcp_ref2`. The merge's own tree fails them too.
- `libuv-history-0099` (merge `4c6008f488`, 2011-12-12): three tests fail: the
  same three. The merge's own tree fails them too.
- `libuv-history-0100` through `libuv-history-0101` (merge `f5c2a4a1ae`,
  2011-12-02): three tests fail: the same three; this tree's runner exits 0
  whatever it counted. The merge's own tree fails them too.

### Today's toolchain, on trees of their own time (class D) — 3 cases

Today's toolchain, on trees written for that of their time. On the merge
commit's own tree each stops the same way.

- `libuv-history-0063` (merge `3d4099ebcb`, 2013-07-25): the first tree with a
  `configure.ac` (2013-07). Today's automake reports the tree's sources in
  subdirectories without `subdir-objects`, the tree's own `-Werror` makes that
  an error, no `Makefile.in` is written, and configure stops: `config.status:
  error: cannot find input file: 'Makefile.in'`.
- `libuv-history-0076` (merge `44f0fcd033`, 2012-11-29): the suite's `make
  test` links `libuv.so` from objects compiled without `-fPIC`, and today's
  linker refuses: `relocation R_X86_64_PC32 against symbol 'uv_ok_' can not be
  used when making a shared object; recompile with -fPIC`.
- `libuv-history-0077` (merge `f352e40e00`, 2012-11-09): the same link,
  refused the same way.

## tokio-history: the 21 of its 25 that do not pass

(2026-11-27.) 25 cases from 17 merge commits, 2016-11 to 2026-05. One case of
each merge was given the registered suite on the case's own tree, cargo test
over the whole workspace. Four pass, 4 cases: `tokio-history-0007`, `-0026`,
`-0087` and `-0118`. The other 21 are here, 13 merges.

### Today's rustc, its standard library and today's crates, on trees of their own time (class D) — 21 cases

Each merge below was also run on the merge commit's own tree, with the
harness's dependency recovery applied there as well, and fails the same test
or the same compile. The trees of `-0100`, `-0106`, `-0107` and `-0117` were
run once more with their own lints kept to warnings (RUSTFLAGS=--cap-
lints=warn): none passes that way either.

- `tokio-history-0037` through `tokio-history-0038` (merge `9faea740df`,
  2025-04-07): `process_spawned_and_wait_in_different_runtime` fails: a child
  spawned in one runtime and waited for in another is refused with "A Tokio
  1.x context was found, but it is being shutdown". The other 76 test binaries
  pass.
- `tokio-history-0042` (merge `e3c3a56718`, 2025-04-04): the same test, with
  the same message. The other 76 test binaries pass.
- `tokio-history-0046` (merge `c1c8d1033d`, 2025-04-04): the same test, with
  the same message. The other 76 test binaries pass.
- `tokio-history-0054` (merge `22b3a65934`, 2023-12-19): `open_options_mode`
  fails: the test reads the mode back out of the Debug text of std's
  OpenOptions and expects "mode: 420 " in it, which today's standard library
  prints otherwise.
- `tokio-history-0058` (merge `ccb37c4f39`, 2023-09-22): the same test:
  today's standard library prints OpenOptions' Debug text otherwise.
- `tokio-history-0083` (merge `0d8fe5fe75`, 2023-01-17): `join_size` fails: it
  asserts that a future joining two others takes 32 bytes, and today's rustc
  lays it out in 16.
- `tokio-history-0098` (merge `42d5a9fcd4`, 2022-05-14): `join_size` fails the
  same way: 16 bytes where the test asserts 32.
- `tokio-history-0100` (merge `0de05422ce`, 2021-07-26): the library does not
  compile: it denies `unused_must_use`, and today's rustc reports the output
  of `yield_now` (time/clock.rs). With the lints kept to warnings it compiles,
  and the suite stops in the `watch` test of tokio-stream, whose import of
  `tokio_stream::wrappers::WatchStream` does not resolve.
- `tokio-history-0106` (merge `085f819f28`, 2021-01-28): the library does not
  compile: `#[doc(inline)]` on an item that is not a `use`, which today's
  rustc refuses, and a `drop` of a `ManuallyDrop`, which it refuses too. With
  the lints kept to warnings the suite stops in a test of tokio-util, whose
  import of `tokio_util::io` does not resolve.
- `tokio-history-0107` through `tokio-history-0111` (merge `2348f678e6`,
  2020-09-21): the library does not compile: the same `#[doc(inline)]`, a
  `#[deprecated]` on a trait implementation, and the same `drop`. With the
  lints kept to warnings the suite runs, and `join_size` is the one test that
  fails.
- `tokio-history-0112` through `tokio-history-0114` (merge `8d0f102de8`,
  2019-06-05): `tokio-io` does not compile: `tokio-io/src/_tokio_codec/mod.rs`
  carries `#![doc(html_root_url = ...)]` as an inner attribute of a module,
  which today's rustc accepts at the crate level only.
- `tokio-history-0115` through `tokio-history-0116` (merge `38092010c4`,
  2019-05-14): the same attribute, refused the same way.
- `tokio-history-0117` (merge `fd37fb0f17`, 2018-01-26): the library of 2018
  does not compile: its `try!` macros and bare trait objects are errors under
  a tree that denies deprecations (28 errors), and with the lints kept to
  warnings twelve remain, a method called with one argument where today's
  takes two and mismatched types.

## sea-orm-history: the 14 of its 29 that do not pass

(2026-11-27.) 29 cases from 20 merge commits, 2021-05 to 2024-05. One case of
each merge was given the registered suite on the case's own tree, cargo test
over the whole workspace. Eleven pass, 15 cases: `sea-orm-history-0003`,
`-0004` through `-0006`, `-0014`, `-0017` through `-0019` and `-0020` through
`-0026`. The other 14 are here, 9 merges.

### The merge commit's own tree is red (class A) — 3 cases

- `sea-orm-history-0015` through `sea-orm-history-0016` (merge `5339696da2`,
  2021-10-12): the library does not compile: `src/entity/active_model.rs`
  names `DatabaseConnection` without importing it, and a trait bound on `Self`
  does not hold (six errors), on the merge's own tree too.
- `sea-orm-history-0027` (merge `ab7e7f3401`, 2021-09-01): the library does
  not compile: its `try_get` returns `Result<Self, TryGetError>` where the
  `TryGetable` trait of sea-query 0.15.0, the release its manifest resolves,
  wants `Result<Self, DbErr>` (20 errors), on the merge's own tree too.

### Today's rustdoc, and upstream branches that are no longer there (class D) — 11 cases

Dependencies resolve on the day of the run. Each merge below was also run on
the merge commit's own tree, with the harness's dependency recovery applied
there as well, and fails the same way or stops one step later.

- `sea-orm-history-0001` (merge `605ea19672`, 2024-05-09): `update_7` and
  `update_8` fail: the SQL the tree builds quotes the type of a cast
  (`CAST('EverydayTea' AS "tea")`) where the tests expect it bare. The tree
  requires a release candidate of sea-query and cargo resolves 0.31.1, which
  postdates the tree. 177 tests pass. The merge's own tree fails the same two.
- `sea-orm-history-0002` (merge `3219e6ff42`, 2022-10-17): the tree's `sea-
  query` dependency names a branch of the upstream repository that is no
  longer there (`sqlite-bind-decimals`), and cargo cannot resolve it.
- `sea-orm-history-0007` through `sea-orm-history-0008` (merge `0bbb50b7f6`,
  2021-11-03): the tree's `sea-query` dependency names the upstream's default
  branch, which now serves 1.0.2 where the tree requires ^0.26.4. On the
  merge's own tree, with the harness's recovery pinning an older tag, the
  `transaction_tests` binary does not compile.
- `sea-orm-history-0009` through `sea-orm-history-0012` (merge `6018d3f1b9`,
  2021-11-02): the tree's `sea-query` dependency names a branch that is no
  longer there (`sea-orm/active-enum-1`).
- `sea-orm-history-0013` (merge `a1382b1b41`, 2021-10-29): nine doctests of
  sea-orm-macros fail: their code imports `sea_orm` and derives from it, and
  today's rustdoc does not link the crate into them. The other 17 test
  binaries pass. The merge's own tree fails the same nine.
- `sea-orm-history-0028` (merge `e65db62e13`, 2021-07-12): the tree's `strum`
  dependency names a branch of an upstream fork that is no longer there (`sea-
  orm`), and cargo cannot resolve it.
- `sea-orm-history-0029` (merge `73ed4b6f81`, 2021-05-27): a doctest of
  `EntityTrait::find_by` fails: it expects the value bound into the SQL
  (`11`), and the run prints the placeholder (`$1`). The merge's own tree
  fails it too.

## serde-history: the 26 of its 45 that do not pass

(2026-11-27.) 45 cases from 23 merge commits, 2015-03 to 2025-09. One case of
each merge was given the registered suite on the case's own tree, cargo test
over the workspace with today's rustc kept to warnings and the crate that
needs a nightly compiler left out. Ten pass, 19 cases: `serde-history-0005`
through `-0023`. The other 26 are here, 13 merges.

### Today's compiler and crates, on trees of their own time (class D) — 26 cases

Each merge below was run on the merge commit's own tree as well, with the same
command, and fails the same way.

- `serde-history-0001` through `serde-history-0002` (merge `373b11dda7`,
  2025-09-15): `trybuild`, which the tree requires as 1.0.108 and cargo
  resolves to 1.0.125 (the tree has no lock file), does not compile: its
  `toml` dependency brings the published `serde_core` beside the tree's own
  crate of that name, and the `Deserialize` derives on three of its manifest
  structs satisfy neither (E0277, three errors).
- `serde-history-0003` through `serde-history-0004` (merge `69072f2423`,
  2025-09-15): `trybuild`, which the tree requires as 1.0.108 and cargo
  resolves to 1.0.125 (the tree has no lock file), does not compile: its
  `toml` dependency brings the published `serde_core` beside the tree's own
  crate of that name, and the `Deserialize` derives on three of its manifest
  structs satisfy neither (E0277, three errors).
- `serde-history-0024` through `serde-history-0025` (merge `ea702755a2`,
  2017-01-23): the doctest of `Serializer::serialize_bytes` does not compile:
  its code is a signature sketch, a call on `self` outside any method (E0424,
  E0425).
- `serde-history-0026` (merge `d161911c63`, 2017-01-23): the doctest of
  `Serializer::serialize_bytes` does not compile: its code is a signature
  sketch, a call on `self` outside any method (E0424, E0425).
- `serde-history-0027` (merge `3c88a93fb2`, 2017-01-21): the doctest of
  `Serializer::serialize_bytes` does not compile: its code is a signature
  sketch, a call on `self` outside any method (E0424, E0425).
- `serde-history-0028` through `serde-history-0030` (merge `bf873a7b3f`,
  2017-01-08): the doctest of `Serializer::serialize_bytes` does not compile:
  its code is a signature sketch, a call on `self` outside any method (E0424,
  E0425).
- `serde-history-0031` (merge `1236889664`, 2016-02-14): `serde_codegen` does
  not compile: its dependency `syntex_syntax` 0.28.0 fails under today's rustc
  in 236 places, the derive macros `RustcEncodable` and `RustcDecodable` among
  them.
- `serde-history-0032` through `serde-history-0035` (merge `561a373d19`,
  2016-02-12): `serde_codegen` does not compile: its dependency
  `syntex_syntax` 0.28.0 fails under today's rustc in 236 places, the derive
  macros `RustcEncodable` and `RustcDecodable` among them.
- `serde-history-0036` through `serde-history-0037` (merge `9ae47a261e`,
  2016-01-28): `serde_codegen` does not compile: its dependency
  `syntex_syntax` 0.28.0 fails under today's rustc in 236 places, the derive
  macros `RustcEncodable` and `RustcDecodable` among them.
- `serde-history-0038` through `serde-history-0042` (merge `42b8b6153e`,
  2016-01-18): `serde_codegen` does not compile: its dependency
  `syntex_syntax` 0.28.0 fails under today's rustc in 236 places, the derive
  macros `RustcEncodable` and `RustcDecodable` among them.
- `serde-history-0043` (merge `8663435a05`, 2015-07-23): the library does not
  compile: at one place the size of `Self` is not known at compilation time
  (E0277), which today's rustc does not accept.
- `serde-history-0044` (merge `ff214643ce`, 2015-07-16): the library does not
  compile: at one place the size of `Self` is not known at compilation time
  (E0277), which today's rustc does not accept.
- `serde-history-0045` (merge `033b039284`, 2015-03-03): cargo refuses the
  manifest: the `serde_macros` dependency is given as a table where today's
  cargo reads a string.

## nlohmann-json-history: the 26 of its 71 that do not pass

(2026-11-27.) 71 cases from 41 merge commits, 2015-01 to 2021-07. One case of
each merge was given the registered suite on the case's own tree, the command
building the tests itself. Twenty pass, 45 cases: `nlohmann-json-history-0001`
through `-0034`, `-0037` through `-0039`, `-0064` through `-0071`. The other
26 are here, 21 merges.

### The merge commit's tree passes and the harness's does not (class B) — 2 cases

- `nlohmann-json-history-0035` through `nlohmann-json-history-0036` (merge
  `2a63869159`, 2018-10-17): the harness's tree, flattened, carries an older
  `test/src/unit-bson.cpp` against the library of the merge: two checks of its
  incomplete-input test expect the older message text, and `test-bson` fails.
  On the merge commit's own tree the suite passes, 80 of 80.

### Today's C++ library and CMake, on trees of their own time (class D) — 24 cases

Each merge below was run on the merge commit's own tree as well, with the same
command, and fails the same way. The error lines were read on the harness
trees of nlohmann-json-history-0040, -0049 and -0063; the others stop with the
same exit and in the same time.

- `nlohmann-json-history-0040` (merge `aad55219f8`, 2017-07-30): the test
  build stops in the tree's precompiled-header helper (`cmake/cotire.cmake`):
  today's CMake no longer takes a minimum version below 3.5.
- `nlohmann-json-history-0041` through `nlohmann-json-history-0043` (merge
  `a690a9f2d2`, 2017-03-29): the test build stops in the tree's precompiled-
  header helper (`cmake/cotire.cmake`): today's CMake no longer takes a
  minimum version below 3.5.
- `nlohmann-json-history-0044` (merge `f47cf152a8`, 2017-03-26): the test
  build stops in the tree's precompiled-header helper (`cmake/cotire.cmake`):
  today's CMake no longer takes a minimum version below 3.5.
- `nlohmann-json-history-0045` (merge `a93ec07c8c`, 2017-03-24): the test
  build stops in the tree's precompiled-header helper (`cmake/cotire.cmake`):
  today's CMake no longer takes a minimum version below 3.5.
- `nlohmann-json-history-0046` (merge `63c2c62f19`, 2017-03-14): the test
  build stops in the tree's precompiled-header helper (`cmake/cotire.cmake`):
  today's CMake no longer takes a minimum version below 3.5.
- `nlohmann-json-history-0047` (merge `855cdcf05c`, 2017-03-12): the test
  build stops in the tree's precompiled-header helper (`cmake/cotire.cmake`):
  today's CMake no longer takes a minimum version below 3.5.
- `nlohmann-json-history-0048` (merge `4d7c29923e`, 2017-03-12): the test
  build stops in the tree's precompiled-header helper (`cmake/cotire.cmake`):
  today's CMake no longer takes a minimum version below 3.5.
- `nlohmann-json-history-0049` through `nlohmann-json-history-0050` (merge
  `6408402ad2`, 2017-02-16): the test program does not build: `test/src/unit-
  allocator.cpp` fails a static assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0051` (merge `057b1e606b`, 2017-02-16): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0052` through `nlohmann-json-history-0053` (merge
  `6bf93b3d06`, 2017-02-15): the test program does not build: `test/src/unit-
  allocator.cpp` fails a static assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0054` (merge `926af6d50b`, 2017-02-11): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0055` (merge `8d88a1da2a`, 2017-02-05): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0056` (merge `c236b596c9`, 2017-01-04): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0057` (merge `ea4d71ee21`, 2017-01-02): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0058` (merge `55be721615`, 2016-12-28): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0059` (merge `6fba52b6da`, 2016-12-12): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0060` (merge `a8522f391a`, 2016-11-26): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0061` (merge `1ed510c232`, 2016-11-25): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0062` (merge `ae7aaed4ac`, 2016-08-31): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).
- `nlohmann-json-history-0063` (merge `cda84ba323`, 2016-08-21): the test
  program does not build: `test/src/unit-allocator.cpp` fails a static
  assertion of today's C++ library
  (`allocator_traits<A>::rebind_alloc<A::value_type> must be A`).

## php-history: the 15 of its 177 that do not pass

(2026-11-28.) 177 cases from 147 merge commits, 2026-01 to 2026-09. One case
of each merge was given the registered suite on the case's own tree, 145
merges; 132 passed at once. Three whose first run was red passed twice more on
the same tree, and stay: `php-history-0091`, `-0101` and `-0120`, whose
harness trees are the same as their merge commits' trees in every file and
whose failing tests, of the `lstat_stat` family, pass run alone. 135 merges
pass, 162 cases. The other 15 are here: 14 merges whose tree does not pass,
and four cases the harness cannot draw.

### The merge commit's tree passes and the harness's does not (class B) — 5 cases

Each harness tree below differs from the merge commit's tree in the file of
its failing test alone (a `diff -rq` of the two trees, each materialized as
the harness materializes it): the harness's tree carries the test in its older
form against the code of the merge. The test fails there run alone and in the
whole suite, and the suite fails again on a second run. On the merge commit's
own tree the whole suite passes.

- `php-history-0020` through `php-history-0021` (merge `be6fa2bc48`,
  2026-08-05): `ext/session/tests/user_session_module/gh23043.phpt` expects
  the older text of a warning that names the session handler; the code of the
  merge prints the other. The merge commit's tree passes 16209.
- `php-history-0024` (merge `f4397bd1a8`, 2026-08-03): three reflection tests
  of null bytes in error messages (`ext/reflection/tests/gh22905/`) expect the
  older messages; the code of the merge prints others. The merge commit's tree
  passes 16206.
- `php-history-0051` (merge `fd7e1e2161`, 2026-07-13): the reflection test of
  an enum case's doc comment (`ext/reflection/tests/gh22681/`) expects the
  older dump, a class holding a constant where the code of the merge prints an
  enum holding a case. The merge commit's tree passes 15641.
- `php-history-0236` (merge `8389197768`, 2025-10-13): the test of a coercion
  in the options of `unserialize()` (`ext/standard/tests/serialize/`) stands
  in its older form against the fixed code. The merge commit's tree passes
  14036.

### Today's PHP, run on the generator of a PHP 8.4 tree (class D) — 4 cases

The four merges below merge the 8.3 branch into the 8.4 branch, and their
harness trees are the same as their merge commits' trees in every file. On the
harness tree the build regenerates the VM headers and stops in
`Zend/zend_vm_opcodes.h`: the generated line names an empty `ZEND_VM_KIND`.
The host's PHP 8.5 is a hybrid-VM build and defines `ZEND_VM_KIND` at start-
up, as the name of its own kind. The generator of that branch uses the same
constant for its default and defines it only where it is not defined yet, so
the default is never set and the table of the kinds' names is read under a key
it has not. Run by the host's PHP on the merge commit's own generator and
definition, outside any build, it gives the same two warnings and the same
empty line, where the committed header names the kind. On the merge commit's
own tree the build leaves the committed headers alone and passes.

- `php-history-0218` (merge `ad248cfe58`, 2025-11-05): the build stops as
  described and no test runs; the merge commit's tree passes 14046.
- `php-history-0238` (merge `39ef16a496`, 2025-10-13): the build stops as
  described and no test runs; the merge commit's tree passes 14035.
- `php-history-0241` (merge `aa1585f110`, 2025-10-12): the build stops as
  described and no test runs; the merge commit's tree passes 14034.
- `php-history-0244` (merge `da7558ab4e`, 2025-10-09): the build stops as
  described and no test runs; the merge commit's tree passes 14033.

### The merge commit's own tree is red (class A) — 2 cases

The trees below differ from their merge commits' trees in nothing that the
suite reads (one in `NEWS` alone, one in an unrelated test of `ctype`), and
the suite fails on both.

- `php-history-0113` (merge `a6566e776d`, 2026-04-24): the PDO test of the
  error cases of `setFetchMode()`
  (`ext/pdo/tests/pdo_set_fetch_mode_errors.phpt`, run through the sqlite
  driver) expects a mode to be accepted where the code of the merge throws a
  `ValueError`. It fails run alone, and the whole suite fails on it again; the
  harness tree and the merge commit's differ in `NEWS` alone. The six
  `lstat_stat` tests of the sweep's first run passed run alone.
- `php-history-0235` (merge `c2fd6d6c44`, 2025-10-15): eight tests fail, seven
  of them run alone as well. Five tests of `stream_isatty` (`tests/output/`)
  are the same files as on the 8.4 tree of two days before, where the suite
  passes: the difference is in this branch's own backport.
  `ext/standard/tests/file/disk_free_space_basic.phpt` stands here in its
  older form, which wants the reported free space to drop after a write of 64
  KB; on this filesystem it does not (the same number before and after), and
  the 8.4 tree already takes the other comparison. The DOM test
  `ext/dom/tests/gh10234.phpt` differs from the 8.4 tree's in three lines and
  fails its comparison here.

### The harness cannot draw the case (class B) — 4 cases

A conflict file over 1 MiB is dropped by the harness's own draw (the size
guard of `load_cases`): the case is never materialized, built or measured
here, and so cannot pass. Three of the four have their conflict in the
generated VM executor, one in the generated timezone database.

- `php-history-0089` (merge `fc450aef69`, 2026-05-18):
  `Zend/zend_vm_execute.h`, 3.8 MiB.
- `php-history-0122` (merge `b6bee2cde9`, 2026-04-08):
  `Zend/zend_vm_execute.h`, 3.8 MiB.
- `php-history-0153` (merge `9daecc18e0`, 2026-03-02):
  `ext/date/lib/timezonedb.h`, 6.3 MiB.
- `php-history-0176` (merge `b95d2ee70a`, 2026-01-15):
  `Zend/zend_vm_execute.h`, 4.0 MiB.

## redis-history: the 31 of its 54 that do not pass

(2026-11-29.) 54 cases from 44 merge commits, 2010-03 to 2020-03. One case of
each merge was given the registered suite on the case's own tree, with one
client where the tree's runner takes the option. A tree that was red was run
again, and a tree that was green too where its suite holds the replication
test: a red first run counts once a second agrees with it, and a green one is
kept only when a second agrees with it. 22 merges pass, 23 cases; three of the
kept trees failed a run after they were kept or in between, one of them twice
(the newest on the psync2 count test, in the check of the registered commands),
and stand on their passes. The other 31 are here, 22 merges.

### The merge commit's own tree does not pass either (class A) — 11 cases

Each tree below was run again on the merge commit's own tree, with the same
build and suite, and does not pass there either. For the two trees of 2011 the
bundled hiredis was given the harness's fix on that tree as well, or today's
compiler would have stopped there before their own files were reached.

- `redis-history-0011` through `redis-history-0014` (merge `0db3b0a0ff`,
  2019-10-16): the build stops at the link: `src/lolwut.c` calls a command the
  tree defines nowhere. Short of the suite in the sweep. The merge commit's
  own tree does not build either.
- `redis-history-0026` (merge `f63e81c202`, 2018-08-25): `src/config.c`, the
  case's own file, does not parse once its resolution is in place: an `else`
  with no `if` left before it. Short of the suite in the sweep. The merge
  commit's own tree does not build either.
- `redis-history-0032` (merge `8562798308`, 2012-03-09): two tests fail: the
  hard limit on a client's output buffer, and the connection of several
  replicas at once. The helper of this tree fixes sixteen clients and has no
  option for one; the suite ran as the tree wrote it. Red in the sweep and red
  again. The merge commit's own tree fails the suite as well.
- `redis-history-0035` through `redis-history-0036` (merge `0681c5ad84`,
  2011-07-12): `src/config.c`, the case's own file, ends inside an open
  construct once its resolution is in place, at its last line; its sibling,
  the other case of the merge, builds no better. Short of the suite in the
  sweep. The merge commit's own tree does not build either.
- `redis-history-0038` (merge `7d8c555e92`, 2011-04-06): the server of the
  tree crashes in a sorted-set union test (`tests/unit/type/zset.tcl`, the
  union of two sets), and the suite stops there. Red in the sweep and red
  again. The merge commit's own tree fails the suite as well.
- `redis-history-0047` (merge `4b93e5e267`, 2010-08-25): `src/redis-cli.c`,
  the case's own file, reads a member its `struct config` has not. Short of
  the suite in the sweep. The merge commit's own tree does not build either.
- `redis-history-0052` (merge `c1d57a1063`, 2010-03-09): the server of the
  tree closes the connection in the sorted-set union test of the 2010 script,
  and the suite stops there. Red in the sweep and red again. The merge
  commit's own tree fails the suite as well.

### The suite's replication test, on this host (class D) — 20 cases

The trees of 2018-07 to 2019-12 carry a test that brings replicas back one
after another and wants the sum of their full resynchronizations to be exactly
four; on this host the failing runs find five to sixteen. The test passes on
some runs of one and the same tree, so one more run on the merge commit's tree
would have said nothing about the materialization: none was made. The rule of
the rest was kept: a red first run counts once a second agrees with it, and a
green one is kept only when a second agrees with it.

- `redis-history-0003` (merge `2968d8e3cb`, 2019-12-12): a replication test
  fails: red in the sweep and red again.
- `redis-history-0004` (merge `64c2508ee3`, 2019-11-21): a replication test
  fails: red in the sweep and red again.
- `redis-history-0005` (merge `70469b76d6`, 2019-11-21): a replication test
  fails: red in the sweep and red again.
- `redis-history-0006` (merge `e7144fbed8`, 2019-11-19): a replication test
  fails: red in the sweep and red again.
- `redis-history-0007` through `redis-history-0008` (merge `18b62a51e2`,
  2019-11-04): a replication test fails: red in the sweep and red again.
- `redis-history-0009` (merge `da44c54897`, 2019-11-04): a replication test
  fails: green in the sweep, then red and red.
- `redis-history-0010` (merge `fb1f4f4e7e`, 2019-10-25): a replication test
  fails: green in the sweep, then red and red.
- `redis-history-0015` (merge `bf759cc9c3`, 2019-10-04): a replication test
  fails: red in the sweep, then green and red.
- `redis-history-0016` through `redis-history-0018` (merge `d5c14c70b7`,
  2019-09-30): a replication test fails: red in the sweep, then green and red.
- `redis-history-0019` (merge `6129758558`, 2019-09-27): a replication test
  fails: green in the sweep, then red and red.
- `redis-history-0020` (merge `2303ba1441`, 2019-08-31): a replication test
  fails: red in the sweep and red again.
- `redis-history-0021` (merge `e5187ad2ae`, 2019-07-30): a replication test
  fails: green in the sweep, then red and red.
- `redis-history-0022` through `redis-history-0024` (merge `adfaf548e3`,
  2019-01-21): a replication test fails: red in the sweep, then green and red.
- `redis-history-0027` (merge `0420c3276f`, 2018-07-10): a replication test
  fails: red in the sweep and red again.
- `redis-history-0028` (merge `cbb2ac0799`, 2018-07-03): a replication test
  fails: red in the sweep and red again.

## duckdb-history: the 506 of its 508 that are not picked, for want of a measured oracle

(2026-11-29.) 508 cases from 190 merge commits, all of 2026. For now a case is
picked only when an oracle of it is measured to pass here (the user's
direction of that day): the human's resolution put in the conflict's place,
then the registered build and the registered suite. One case of each of 186
merges is given that measurement on its tree, as the trial program builds it;
2 cases are so measured to pass, of 1 merge. The tree the trial program builds
is the merge commit's own in 34 of the 186 merges compared. Of the other 152,
99 keep files the merge deleted and differ in nothing else; 53 differ besides,
in the content of other files or in files the merge has. So a red measurement
here says that the human's resolution does not build or pass on this machine;
it does not say that no resolution could. These cases stay in the corpus with
their files, listed as not picked; a merge whose oracle is measured to pass
comes out of the list.

### The human's resolution does not build or pass here (measured) — 54 cases

One case of each of these merges was given the registered commands on its
tree, with the human's resolution in the conflict's place. That is all a line
below says: the human's resolution did not build there, or did not pass the
suite. No other resolution was tried.

- `duckdb-history-0001` through `duckdb-history-0002` (merge `6704c2722c`,
  2026-09-03): the suite fails one test,
  `test/extension/test_loadable_grammar_extension.test:13`: it sets
  `debug_heap_based_parser`, a setting the tree defines nowhere (the tree
  names `heap_based_parser`). The harness's tree is here the merge commit's
  own.
- `duckdb-history-0003` through `duckdb-history-0005` (merge `d5af39378c`,
  2026-09-03): the build stops in
  `src/planner/subquery/flatten_dependent_join.cpp`:
  `RewriteCorrelatedAggregates` is not declared. The merge commit renamed that
  class across headers, outside the conflict file; the harness's tree keeps
  the older headers, and 101 files the merge deleted.
- `duckdb-history-0006` through `duckdb-history-0050` (merge `fed74951ba`,
  2026-09-03): the suite fails one test,
  `test/sql/optimizer/topn_window_elimination_max_n.test:24`: the merge commit
  changed that test's pattern, outside the conflict file, and the harness's
  tree carries the older text.
- `duckdb-history-0051` through `duckdb-history-0052` (merge `3610b292d5`,
  2026-09-03): the suite fails six tests, the corrupted-file tests of the ALP
  and ALPRD compressions (`alp_corrupted_offsets.test` and five more), which
  the merge deleted and the harness's tree keeps, with their fixtures.
- `duckdb-history-0053` (merge `54dcf000cb`, 2026-09-03): the suite fails six
  tests of that same family (`alp_corrupted_exception_position.test` and five
  more), which the merge deleted and the harness's tree keeps.
- `duckdb-history-0054` (merge `5f96ff421e`, 2026-09-01): as `-0001`:
  `test/extension/test_loadable_grammar_extension.test:13`, a setting the tree
  defines nowhere.

### Not measured here yet — 452 cases

These merges' trees have not been given the registered build and suite with
the human's resolution in place; each takes about three quarters of an hour of
one build job. Nothing is known of an oracle of theirs: they are listed so
that none is picked before one is measured to pass. `duckdb-history-0107`
through `duckdb-history-0108` are each the one case of another merge, and over
the one-mebibyte guard the trial program draws under. Seven cases the judgment
of 2026-11-19 registered are counted in the two groups above where their merge
is: their files are gone, and their ids stay listed under that judgment.

## Families that left the corpus whole

A family none of whose merges can pass on this machine leaves the fetch
registry and the clone registry, and its data leaves with it: there is no
id left to list below. What was measured on each is kept here, as the
reasons above are.

### requests-history (2026-11-27)

38 cases from 28 merge commits, 2011-02 to 2023-08. One case of each merge
was given the tree's own suite on the case's tree and on the merge commit's
own tree: pytest over `tests/` where the tree has that directory and over
`test_requests.py` where it does not, the tree installed, with today's test
tools unpinned (the trees pin pytest 6.2.5 and 2.8.7, which do not run on
Python 3.14). No merge passes, on either tree.

- Ten merges of 2011-02 to 2011-10 are Python 2: `setup.py` imports the
  root modules by their bare names (`from core import *`), and the tree
  cannot be installed on Python 3.14.
- Seventeen merges of 2011-10 to 2016-03 import the standard library's
  `cgi` (`requests/utils.py:12`), which Python 3.13 removed.
- The newest tree (2023-08) installs and runs its suite. With the SOCKS
  extra its dev requirements ask for, 580 tests pass and one fails:
  `test_redirecting_to_bad_url[http://localhost:-1-InvalidURL]` expects
  `InvalidURL` from a redirect to that URL, and with today's urllib3 (2.8;
  the tree pins only `<3`) nothing is raised.

### polars-history (2026-11-27)

27 cases from 4 merge commits, 2020-10 to 2021-06. One case of each merge
was given the repository's own suite on the case's tree and on the merge
commit's own tree: `make test` in polars/ for the two of 2021-06 (three
packages, all features) and `cargo test --all-features` in polars/ for the
two of 2020. No merge passes, on either tree, and `cargo test` at the
root does not pass either. The project built these trees on a nightly
compiler of their time; under today's stable one they stop in a
dependency: `packed_simd_2` 0.3.8 does not compile (required directly by
the older merge of 2020, and brought in by the `simd` feature in the other
three), and that older merge's `arrow` 1.0.1 uses `#![feature]`. The two
of 2021 do not compile with default features either (`polars-io` in one,
`polars-core` in the other). On the bare merge tree of the merge of
2020-12, cargo first fails to resolve `ahash` ^0.5; the harness's tree,
with that requirement relaxed, stops in `packed_simd_2`.

### protobuf-history (2026-11-29)

72 cases from 39 merge commits, 2017-07 to 2023-08. One case of each merge
was given a command for its own layout on the case's tree — cmake with the
tests on, or the tree's own `autogen.sh` and `make check` on an autotools
tree — under the trial program's compiler cache and one build job. No merge
passes.

- Nine merges of 2022-03 to 2023-08 carry a `CMakeLists.txt` at the root.
  Configured with the tests on and their submodules populated, the build
  did not finish in the hour the suite has, peaking near 5 GB
  (`protobuf-history-0001`, `-0014`, `-0015`, `-0017`, `-0019`, `-0023`,
  `-0025`, `-0034`, `-0036`).
- Three of that layout stop sooner: the configure of 2022-12 refuses for a
  `third_party/utf8_range` that the harness's tree leaves empty (`-0006`);
  the build of 2022-09 stops in a unit test's source under today's
  compiler (`io/zero_copy_stream_unittest.cc`: no `std::mutex`, a lambda's
  capture not found; `-0021`); the link of 2022-04 looks for Abseil's
  libraries under their target names (`-0035`).
- Six merges of 2020-10, the month upstream built with Bazel alone and
  kept a `CMakeLists.txt`: three of them generate no test (`-0060`,
  `-0061`, `-0062`), two stop at once in `upb/decode_fast.c`, which calls
  a builtin today's GCC does not have (`-0058`, `-0059`), and one lacks a
  header of its own (`upb/decode.int.h`; `-0063`).
- Four merges carry a Bazel workspace and nothing this harness can run
  (`-0037`, `-0038`, `-0040`, `-0056`).
- Seventeen merges of 2017-07 to 2022-02 carry autotools. The four oldest
  (`-0072`, `-0071`, `-0070`, `-0068`) build for ten minutes and stop in
  `repeated_field.h`: today's C++ library deprecates `std::iterator`, and
  the tree compiles with warnings taken for errors. The thirteen newer
  stop at once at `make check`, at their test framework:
  `third_party/googletest` is a submodule the harness's tree holds as a
  directory with nothing in it but what `autogen.sh` made, and the
  autotools prepare gives the harness no failure to key its population on.
  Measured further on one tree, that of 2021-04 (`-0055`), with the
  framework put in place by hand: the library itself stops in
  `compiler/cpp/cpp_parse_function_generator.cc` under today's compiler.
  The other twelve were not measured past the framework.

## The exclusion list (machine-greppable)

```
duckdb-history-0004
duckdb-history-0117
duckdb-history-0118
duckdb-history-0129
duckdb-history-0133
duckdb-history-0134
duckdb-history-0149
# class C: zenodo-hdiff, no repository to build or test in
zenodo-hdiff-0001
zenodo-hdiff-0002
zenodo-hdiff-0003
zenodo-hdiff-0004
zenodo-hdiff-0005
zenodo-hdiff-0006
zenodo-hdiff-0007
zenodo-hdiff-0008
zenodo-hdiff-0009
zenodo-hdiff-0010
zenodo-hdiff-0011
zenodo-hdiff-0012
zenodo-hdiff-0013
zenodo-hdiff-0014
zenodo-hdiff-0015
zenodo-hdiff-0016
zenodo-hdiff-0017
zenodo-hdiff-0018
zenodo-hdiff-0019
zenodo-hdiff-0020
zenodo-hdiff-0021
zenodo-hdiff-0022
zenodo-hdiff-0023
zenodo-hdiff-0024
zenodo-hdiff-0025
zenodo-hdiff-0026
zenodo-hdiff-0027
zenodo-hdiff-0028
zenodo-hdiff-0029
zenodo-hdiff-0030
zenodo-hdiff-0031
zenodo-hdiff-0032
zenodo-hdiff-0033
zenodo-hdiff-0034
zenodo-hdiff-0035
zenodo-hdiff-0036
zenodo-hdiff-0037
zenodo-hdiff-0038
zenodo-hdiff-0039
zenodo-hdiff-0040
zenodo-hdiff-0041
zenodo-hdiff-0042
zenodo-hdiff-0043
zenodo-hdiff-0044
zenodo-hdiff-0045
zenodo-hdiff-0046
zenodo-hdiff-0047
zenodo-hdiff-0048
zenodo-hdiff-0049
zenodo-hdiff-0050
zenodo-hdiff-0051
zenodo-hdiff-0052
zenodo-hdiff-0053
zenodo-hdiff-0054
zenodo-hdiff-0055
zenodo-hdiff-0056
zenodo-hdiff-0057
zenodo-hdiff-0058
zenodo-hdiff-0059
zenodo-hdiff-0060
zenodo-hdiff-0061
zenodo-hdiff-0062
zenodo-hdiff-0063
zenodo-hdiff-0064
zenodo-hdiff-0065
zenodo-hdiff-0066
zenodo-hdiff-0067
zenodo-hdiff-0068
zenodo-hdiff-0069
zenodo-hdiff-0070
zenodo-hdiff-0071
zenodo-hdiff-0072
zenodo-hdiff-0073
zenodo-hdiff-0074
zenodo-hdiff-0075
zenodo-hdiff-0076
zenodo-hdiff-0077
zenodo-hdiff-0078
zenodo-hdiff-0079
zenodo-hdiff-0080
zenodo-hdiff-0081
zenodo-hdiff-0082
zenodo-hdiff-0083
zenodo-hdiff-0084
zenodo-hdiff-0085
zenodo-hdiff-0086
zenodo-hdiff-0087
zenodo-hdiff-0088
zenodo-hdiff-0089
zenodo-hdiff-0090
zenodo-hdiff-0091
zenodo-hdiff-0092
zenodo-hdiff-0093
zenodo-hdiff-0094
zenodo-hdiff-0095
zenodo-hdiff-0096
zenodo-hdiff-0097
zenodo-hdiff-0098
zenodo-hdiff-0099
zenodo-hdiff-0100
# libgit2-history: the twenty-seven that do not pass (see above)
libgit2-history-0001
libgit2-history-0002
libgit2-history-0006
libgit2-history-0008
libgit2-history-0009
libgit2-history-0010
libgit2-history-0011
libgit2-history-0012
libgit2-history-0013
libgit2-history-0014
libgit2-history-0015
libgit2-history-0016
libgit2-history-0017
libgit2-history-0018
libgit2-history-0019
libgit2-history-0020
libgit2-history-0021
libgit2-history-0022
libgit2-history-0023
libgit2-history-0024
libgit2-history-0025
libgit2-history-0026
libgit2-history-0027
libgit2-history-0028
libgit2-history-0029
libgit2-history-0030
libgit2-history-0031
# laravel-history: the 221 that do not pass (see above)
laravel-history-0007
laravel-history-0008
laravel-history-0009
laravel-history-0010
laravel-history-0011
laravel-history-0012
laravel-history-0013
laravel-history-0014
laravel-history-0015
laravel-history-0016
laravel-history-0017
laravel-history-0018
laravel-history-0019
laravel-history-0020
laravel-history-0021
laravel-history-0022
laravel-history-0023
laravel-history-0043
laravel-history-0044
laravel-history-0045
laravel-history-0046
laravel-history-0047
laravel-history-0048
laravel-history-0049
laravel-history-0050
laravel-history-0051
laravel-history-0052
laravel-history-0053
laravel-history-0054
laravel-history-0055
laravel-history-0056
laravel-history-0057
laravel-history-0058
laravel-history-0059
laravel-history-0060
laravel-history-0061
laravel-history-0062
laravel-history-0063
laravel-history-0064
laravel-history-0065
laravel-history-0066
laravel-history-0067
laravel-history-0068
laravel-history-0069
laravel-history-0070
laravel-history-0071
laravel-history-0072
laravel-history-0073
laravel-history-0074
laravel-history-0075
laravel-history-0076
laravel-history-0077
laravel-history-0078
laravel-history-0079
laravel-history-0080
laravel-history-0081
laravel-history-0082
laravel-history-0083
laravel-history-0084
laravel-history-0085
laravel-history-0086
laravel-history-0087
laravel-history-0088
laravel-history-0089
laravel-history-0090
laravel-history-0091
laravel-history-0092
laravel-history-0093
laravel-history-0094
laravel-history-0095
laravel-history-0096
laravel-history-0097
laravel-history-0098
laravel-history-0099
laravel-history-0100
laravel-history-0101
laravel-history-0102
laravel-history-0103
laravel-history-0104
laravel-history-0105
laravel-history-0106
laravel-history-0107
laravel-history-0108
laravel-history-0109
laravel-history-0110
laravel-history-0111
laravel-history-0112
laravel-history-0113
laravel-history-0114
laravel-history-0115
laravel-history-0116
laravel-history-0117
laravel-history-0118
laravel-history-0119
laravel-history-0120
laravel-history-0121
laravel-history-0122
laravel-history-0123
laravel-history-0124
laravel-history-0125
laravel-history-0126
laravel-history-0127
laravel-history-0128
laravel-history-0129
laravel-history-0130
laravel-history-0131
laravel-history-0132
laravel-history-0133
laravel-history-0134
laravel-history-0135
laravel-history-0136
laravel-history-0137
laravel-history-0138
laravel-history-0139
laravel-history-0140
laravel-history-0141
laravel-history-0142
laravel-history-0143
laravel-history-0144
laravel-history-0145
laravel-history-0146
laravel-history-0147
laravel-history-0148
laravel-history-0149
laravel-history-0150
laravel-history-0151
laravel-history-0152
laravel-history-0153
laravel-history-0154
laravel-history-0155
laravel-history-0156
laravel-history-0157
laravel-history-0158
laravel-history-0159
laravel-history-0160
laravel-history-0161
laravel-history-0162
laravel-history-0163
laravel-history-0164
laravel-history-0165
laravel-history-0166
laravel-history-0167
laravel-history-0168
laravel-history-0169
laravel-history-0170
laravel-history-0171
laravel-history-0172
laravel-history-0173
laravel-history-0174
laravel-history-0175
laravel-history-0176
laravel-history-0177
laravel-history-0178
laravel-history-0179
laravel-history-0180
laravel-history-0181
laravel-history-0182
laravel-history-0183
laravel-history-0184
laravel-history-0185
laravel-history-0186
laravel-history-0187
laravel-history-0188
laravel-history-0189
laravel-history-0190
laravel-history-0191
laravel-history-0192
laravel-history-0193
laravel-history-0194
laravel-history-0195
laravel-history-0196
laravel-history-0197
laravel-history-0198
laravel-history-0199
laravel-history-0200
laravel-history-0201
laravel-history-0202
laravel-history-0203
laravel-history-0204
laravel-history-0205
laravel-history-0206
laravel-history-0207
laravel-history-0208
laravel-history-0209
laravel-history-0210
laravel-history-0211
laravel-history-0212
laravel-history-0213
laravel-history-0214
laravel-history-0215
laravel-history-0216
laravel-history-0217
laravel-history-0218
laravel-history-0219
laravel-history-0220
laravel-history-0221
laravel-history-0222
laravel-history-0223
laravel-history-0224
laravel-history-0225
laravel-history-0226
laravel-history-0227
laravel-history-0228
laravel-history-0229
laravel-history-0230
laravel-history-0231
laravel-history-0232
laravel-history-0233
laravel-history-0234
laravel-history-0235
laravel-history-0236
laravel-history-0237
laravel-history-0238
laravel-history-0239
laravel-history-0240
laravel-history-0241
laravel-history-0242
laravel-history-0243
laravel-history-0244
laravel-history-0245
laravel-history-0246
# flask-history: the 72 that do not pass (see above)
flask-history-0002
flask-history-0003
flask-history-0004
flask-history-0006
flask-history-0007
flask-history-0008
flask-history-0010
flask-history-0012
flask-history-0017
flask-history-0018
flask-history-0019
flask-history-0020
flask-history-0021
flask-history-0023
flask-history-0024
flask-history-0025
flask-history-0032
flask-history-0033
flask-history-0034
flask-history-0035
flask-history-0036
flask-history-0037
flask-history-0039
flask-history-0040
flask-history-0042
flask-history-0043
flask-history-0044
flask-history-0045
flask-history-0046
flask-history-0047
flask-history-0048
flask-history-0049
flask-history-0050
flask-history-0051
flask-history-0052
flask-history-0053
flask-history-0055
flask-history-0056
flask-history-0057
flask-history-0058
flask-history-0059
flask-history-0064
flask-history-0066
flask-history-0067
flask-history-0068
flask-history-0069
flask-history-0070
flask-history-0071
flask-history-0072
flask-history-0073
flask-history-0074
flask-history-0075
flask-history-0076
flask-history-0078
flask-history-0079
flask-history-0080
flask-history-0083
flask-history-0084
flask-history-0085
flask-history-0086
flask-history-0087
flask-history-0089
flask-history-0090
flask-history-0091
flask-history-0092
flask-history-0095
flask-history-0096
flask-history-0097
flask-history-0098
flask-history-0099
flask-history-0100
flask-history-0101
# jsonc-history: the 3 that do not pass (see above)
jsonc-history-0008
jsonc-history-0009
jsonc-history-0017
# fmt-history: the one that does not pass (see above)
fmt-history-0003
# clap-history: the 13 that do not pass (see above)
clap-history-0001
clap-history-0008
clap-history-0009
clap-history-0010
clap-history-0011
clap-history-0012
clap-history-0013
clap-history-0014
clap-history-0015
clap-history-0016
clap-history-0017
clap-history-0018
clap-history-0019
# axum-history: the 6 that do not pass (see above)
axum-history-0029
axum-history-0032
axum-history-0033
axum-history-0034
axum-history-0035
axum-history-0036
# sqlite-history: the 63 that do not pass (see above)
sqlite-history-0001
sqlite-history-0003
sqlite-history-0004
sqlite-history-0011
sqlite-history-0015
sqlite-history-0019
sqlite-history-0022
sqlite-history-0024
sqlite-history-0030
sqlite-history-0031
sqlite-history-0032
sqlite-history-0035
sqlite-history-0036
sqlite-history-0037
sqlite-history-0039
sqlite-history-0040
sqlite-history-0045
sqlite-history-0048
sqlite-history-0054
sqlite-history-0062
sqlite-history-0063
sqlite-history-0064
sqlite-history-0065
sqlite-history-0066
sqlite-history-0069
sqlite-history-0071
sqlite-history-0073
sqlite-history-0074
sqlite-history-0075
sqlite-history-0078
sqlite-history-0084
sqlite-history-0085
sqlite-history-0086
sqlite-history-0087
sqlite-history-0088
sqlite-history-0089
sqlite-history-0094
sqlite-history-0095
sqlite-history-0096
sqlite-history-0103
sqlite-history-0104
sqlite-history-0108
sqlite-history-0109
sqlite-history-0110
sqlite-history-0112
sqlite-history-0113
sqlite-history-0114
sqlite-history-0115
sqlite-history-0116
sqlite-history-0117
sqlite-history-0118
sqlite-history-0119
sqlite-history-0120
sqlite-history-0121
sqlite-history-0122
sqlite-history-0123
sqlite-history-0124
sqlite-history-0126
sqlite-history-0127
sqlite-history-0129
sqlite-history-0130
sqlite-history-0132
sqlite-history-0133
# guzzle-history: the 120 that do not pass (see above)
guzzle-history-0029
guzzle-history-0030
guzzle-history-0031
guzzle-history-0032
guzzle-history-0033
guzzle-history-0113
guzzle-history-0114
guzzle-history-0115
guzzle-history-0151
guzzle-history-0181
guzzle-history-0242
guzzle-history-0243
guzzle-history-0244
guzzle-history-0303
guzzle-history-0304
guzzle-history-0305
guzzle-history-0306
guzzle-history-0307
guzzle-history-0308
guzzle-history-0309
guzzle-history-0310
guzzle-history-0311
guzzle-history-0312
guzzle-history-0313
guzzle-history-0314
guzzle-history-0315
guzzle-history-0316
guzzle-history-0322
guzzle-history-0323
guzzle-history-0325
guzzle-history-0326
guzzle-history-0327
guzzle-history-0328
guzzle-history-0329
guzzle-history-0330
guzzle-history-0331
guzzle-history-0332
guzzle-history-0337
guzzle-history-0338
guzzle-history-0339
guzzle-history-0340
guzzle-history-0341
guzzle-history-0342
guzzle-history-0343
guzzle-history-0344
guzzle-history-0345
guzzle-history-0346
guzzle-history-0347
guzzle-history-0348
guzzle-history-0349
guzzle-history-0350
guzzle-history-0351
guzzle-history-0352
guzzle-history-0353
guzzle-history-0354
guzzle-history-0355
guzzle-history-0356
guzzle-history-0357
guzzle-history-0358
guzzle-history-0359
guzzle-history-0360
guzzle-history-0361
guzzle-history-0362
guzzle-history-0363
guzzle-history-0364
guzzle-history-0365
guzzle-history-0366
guzzle-history-0367
guzzle-history-0368
guzzle-history-0369
guzzle-history-0370
guzzle-history-0371
guzzle-history-0372
guzzle-history-0373
guzzle-history-0374
guzzle-history-0375
guzzle-history-0376
guzzle-history-0377
guzzle-history-0378
guzzle-history-0379
guzzle-history-0380
guzzle-history-0382
guzzle-history-0383
guzzle-history-0384
guzzle-history-0385
guzzle-history-0386
guzzle-history-0387
guzzle-history-0388
guzzle-history-0389
guzzle-history-0390
guzzle-history-0392
guzzle-history-0393
guzzle-history-0394
guzzle-history-0395
guzzle-history-0396
guzzle-history-0397
guzzle-history-0398
guzzle-history-0399
guzzle-history-0400
guzzle-history-0401
guzzle-history-0402
guzzle-history-0403
guzzle-history-0404
guzzle-history-0405
guzzle-history-0406
guzzle-history-0407
guzzle-history-0408
guzzle-history-0409
guzzle-history-0410
guzzle-history-0411
guzzle-history-0412
guzzle-history-0413
guzzle-history-0414
guzzle-history-0415
guzzle-history-0416
guzzle-history-0417
guzzle-history-0419
guzzle-history-0420
guzzle-history-0421
guzzle-history-0422
# libuv-history: the 35 that do not pass (see above)
libuv-history-0026
libuv-history-0027
libuv-history-0030
libuv-history-0031
libuv-history-0032
libuv-history-0040
libuv-history-0042
libuv-history-0048
libuv-history-0050
libuv-history-0051
libuv-history-0052
libuv-history-0053
libuv-history-0063
libuv-history-0076
libuv-history-0077
libuv-history-0078
libuv-history-0079
libuv-history-0080
libuv-history-0081
libuv-history-0085
libuv-history-0086
libuv-history-0087
libuv-history-0088
libuv-history-0089
libuv-history-0090
libuv-history-0091
libuv-history-0092
libuv-history-0094
libuv-history-0095
libuv-history-0096
libuv-history-0097
libuv-history-0098
libuv-history-0099
libuv-history-0100
libuv-history-0101
# tokio-history: the 21 that do not pass (see above)
tokio-history-0037
tokio-history-0038
tokio-history-0042
tokio-history-0046
tokio-history-0054
tokio-history-0058
tokio-history-0083
tokio-history-0098
tokio-history-0100
tokio-history-0106
tokio-history-0107
tokio-history-0108
tokio-history-0109
tokio-history-0110
tokio-history-0111
tokio-history-0112
tokio-history-0113
tokio-history-0114
tokio-history-0115
tokio-history-0116
tokio-history-0117
# sea-orm-history: the 14 that do not pass (see above)
sea-orm-history-0001
sea-orm-history-0002
sea-orm-history-0007
sea-orm-history-0008
sea-orm-history-0009
sea-orm-history-0010
sea-orm-history-0011
sea-orm-history-0012
sea-orm-history-0013
sea-orm-history-0015
sea-orm-history-0016
sea-orm-history-0027
sea-orm-history-0028
sea-orm-history-0029
# serde-history: the 26 that do not pass (see above)
serde-history-0001
serde-history-0002
serde-history-0003
serde-history-0004
serde-history-0024
serde-history-0025
serde-history-0026
serde-history-0027
serde-history-0028
serde-history-0029
serde-history-0030
serde-history-0031
serde-history-0032
serde-history-0033
serde-history-0034
serde-history-0035
serde-history-0036
serde-history-0037
serde-history-0038
serde-history-0039
serde-history-0040
serde-history-0041
serde-history-0042
serde-history-0043
serde-history-0044
serde-history-0045
# nlohmann-json-history: the 26 that do not pass (see above)
nlohmann-json-history-0035
nlohmann-json-history-0036
nlohmann-json-history-0040
nlohmann-json-history-0041
nlohmann-json-history-0042
nlohmann-json-history-0043
nlohmann-json-history-0044
nlohmann-json-history-0045
nlohmann-json-history-0046
nlohmann-json-history-0047
nlohmann-json-history-0048
nlohmann-json-history-0049
nlohmann-json-history-0050
nlohmann-json-history-0051
nlohmann-json-history-0052
nlohmann-json-history-0053
nlohmann-json-history-0054
nlohmann-json-history-0055
nlohmann-json-history-0056
nlohmann-json-history-0057
nlohmann-json-history-0058
nlohmann-json-history-0059
nlohmann-json-history-0060
nlohmann-json-history-0061
nlohmann-json-history-0062
nlohmann-json-history-0063
# php-history: the 15 that do not pass (see above)
php-history-0020
php-history-0021
php-history-0024
php-history-0051
php-history-0113
php-history-0218
php-history-0235
php-history-0236
php-history-0238
php-history-0241
php-history-0244
php-history-0089
php-history-0122
php-history-0153
php-history-0176
# redis-history: the 31 that do not pass (see above)
redis-history-0003
redis-history-0004
redis-history-0005
redis-history-0006
redis-history-0007
redis-history-0008
redis-history-0009
redis-history-0010
redis-history-0011
redis-history-0012
redis-history-0013
redis-history-0014
redis-history-0015
redis-history-0016
redis-history-0017
redis-history-0018
redis-history-0019
redis-history-0020
redis-history-0021
redis-history-0022
redis-history-0023
redis-history-0024
redis-history-0026
redis-history-0027
redis-history-0028
redis-history-0032
redis-history-0035
redis-history-0036
redis-history-0038
redis-history-0047
redis-history-0052
# duckdb-history: not picked for want of a measured oracle (see above)
duckdb-history-0001
duckdb-history-0002
duckdb-history-0003
duckdb-history-0005
duckdb-history-0006
duckdb-history-0007
duckdb-history-0008
duckdb-history-0009
duckdb-history-0010
duckdb-history-0011
duckdb-history-0012
duckdb-history-0013
duckdb-history-0014
duckdb-history-0015
duckdb-history-0016
duckdb-history-0017
duckdb-history-0018
duckdb-history-0019
duckdb-history-0020
duckdb-history-0021
duckdb-history-0022
duckdb-history-0023
duckdb-history-0024
duckdb-history-0025
duckdb-history-0026
duckdb-history-0027
duckdb-history-0028
duckdb-history-0029
duckdb-history-0030
duckdb-history-0031
duckdb-history-0032
duckdb-history-0033
duckdb-history-0034
duckdb-history-0035
duckdb-history-0036
duckdb-history-0037
duckdb-history-0038
duckdb-history-0039
duckdb-history-0040
duckdb-history-0041
duckdb-history-0042
duckdb-history-0043
duckdb-history-0044
duckdb-history-0045
duckdb-history-0046
duckdb-history-0047
duckdb-history-0048
duckdb-history-0049
duckdb-history-0050
duckdb-history-0051
duckdb-history-0052
duckdb-history-0053
duckdb-history-0054
duckdb-history-0057
duckdb-history-0058
duckdb-history-0059
duckdb-history-0060
duckdb-history-0061
duckdb-history-0062
duckdb-history-0063
duckdb-history-0064
duckdb-history-0065
duckdb-history-0066
duckdb-history-0067
duckdb-history-0068
duckdb-history-0069
duckdb-history-0070
duckdb-history-0071
duckdb-history-0072
duckdb-history-0073
duckdb-history-0074
duckdb-history-0075
duckdb-history-0076
duckdb-history-0077
duckdb-history-0078
duckdb-history-0079
duckdb-history-0080
duckdb-history-0081
duckdb-history-0082
duckdb-history-0083
duckdb-history-0084
duckdb-history-0085
duckdb-history-0086
duckdb-history-0087
duckdb-history-0088
duckdb-history-0089
duckdb-history-0090
duckdb-history-0091
duckdb-history-0092
duckdb-history-0093
duckdb-history-0094
duckdb-history-0095
duckdb-history-0096
duckdb-history-0097
duckdb-history-0098
duckdb-history-0099
duckdb-history-0100
duckdb-history-0101
duckdb-history-0102
duckdb-history-0103
duckdb-history-0104
duckdb-history-0105
duckdb-history-0106
duckdb-history-0107
duckdb-history-0108
duckdb-history-0109
duckdb-history-0110
duckdb-history-0111
duckdb-history-0112
duckdb-history-0113
duckdb-history-0114
duckdb-history-0115
duckdb-history-0116
duckdb-history-0119
duckdb-history-0120
duckdb-history-0121
duckdb-history-0122
duckdb-history-0123
duckdb-history-0124
duckdb-history-0125
duckdb-history-0126
duckdb-history-0127
duckdb-history-0128
duckdb-history-0130
duckdb-history-0131
duckdb-history-0132
duckdb-history-0135
duckdb-history-0136
duckdb-history-0137
duckdb-history-0138
duckdb-history-0139
duckdb-history-0140
duckdb-history-0141
duckdb-history-0142
duckdb-history-0143
duckdb-history-0144
duckdb-history-0145
duckdb-history-0146
duckdb-history-0147
duckdb-history-0148
duckdb-history-0150
duckdb-history-0151
duckdb-history-0152
duckdb-history-0153
duckdb-history-0154
duckdb-history-0155
duckdb-history-0156
duckdb-history-0157
duckdb-history-0158
duckdb-history-0159
duckdb-history-0160
duckdb-history-0161
duckdb-history-0162
duckdb-history-0163
duckdb-history-0164
duckdb-history-0165
duckdb-history-0166
duckdb-history-0167
duckdb-history-0168
duckdb-history-0169
duckdb-history-0170
duckdb-history-0171
duckdb-history-0172
duckdb-history-0173
duckdb-history-0174
duckdb-history-0175
duckdb-history-0176
duckdb-history-0177
duckdb-history-0178
duckdb-history-0179
duckdb-history-0180
duckdb-history-0181
duckdb-history-0182
duckdb-history-0183
duckdb-history-0184
duckdb-history-0185
duckdb-history-0186
duckdb-history-0187
duckdb-history-0188
duckdb-history-0189
duckdb-history-0190
duckdb-history-0191
duckdb-history-0192
duckdb-history-0193
duckdb-history-0194
duckdb-history-0195
duckdb-history-0196
duckdb-history-0197
duckdb-history-0198
duckdb-history-0199
duckdb-history-0200
duckdb-history-0201
duckdb-history-0202
duckdb-history-0203
duckdb-history-0204
duckdb-history-0205
duckdb-history-0206
duckdb-history-0207
duckdb-history-0208
duckdb-history-0209
duckdb-history-0210
duckdb-history-0211
duckdb-history-0212
duckdb-history-0213
duckdb-history-0214
duckdb-history-0215
duckdb-history-0216
duckdb-history-0217
duckdb-history-0218
duckdb-history-0219
duckdb-history-0220
duckdb-history-0221
duckdb-history-0222
duckdb-history-0223
duckdb-history-0224
duckdb-history-0225
duckdb-history-0226
duckdb-history-0227
duckdb-history-0228
duckdb-history-0229
duckdb-history-0230
duckdb-history-0231
duckdb-history-0232
duckdb-history-0233
duckdb-history-0234
duckdb-history-0235
duckdb-history-0236
duckdb-history-0237
duckdb-history-0238
duckdb-history-0239
duckdb-history-0240
duckdb-history-0241
duckdb-history-0242
duckdb-history-0243
duckdb-history-0244
duckdb-history-0245
duckdb-history-0246
duckdb-history-0247
duckdb-history-0248
duckdb-history-0249
duckdb-history-0250
duckdb-history-0251
duckdb-history-0252
duckdb-history-0253
duckdb-history-0254
duckdb-history-0255
duckdb-history-0256
duckdb-history-0257
duckdb-history-0258
duckdb-history-0259
duckdb-history-0260
duckdb-history-0261
duckdb-history-0262
duckdb-history-0263
duckdb-history-0264
duckdb-history-0265
duckdb-history-0266
duckdb-history-0267
duckdb-history-0268
duckdb-history-0269
duckdb-history-0270
duckdb-history-0271
duckdb-history-0272
duckdb-history-0273
duckdb-history-0274
duckdb-history-0275
duckdb-history-0276
duckdb-history-0277
duckdb-history-0278
duckdb-history-0279
duckdb-history-0280
duckdb-history-0281
duckdb-history-0282
duckdb-history-0283
duckdb-history-0284
duckdb-history-0285
duckdb-history-0286
duckdb-history-0287
duckdb-history-0288
duckdb-history-0289
duckdb-history-0290
duckdb-history-0291
duckdb-history-0292
duckdb-history-0293
duckdb-history-0294
duckdb-history-0295
duckdb-history-0296
duckdb-history-0297
duckdb-history-0298
duckdb-history-0299
duckdb-history-0300
duckdb-history-0301
duckdb-history-0302
duckdb-history-0303
duckdb-history-0304
duckdb-history-0305
duckdb-history-0306
duckdb-history-0307
duckdb-history-0308
duckdb-history-0309
duckdb-history-0310
duckdb-history-0311
duckdb-history-0312
duckdb-history-0313
duckdb-history-0314
duckdb-history-0315
duckdb-history-0316
duckdb-history-0317
duckdb-history-0318
duckdb-history-0319
duckdb-history-0320
duckdb-history-0321
duckdb-history-0322
duckdb-history-0323
duckdb-history-0324
duckdb-history-0325
duckdb-history-0326
duckdb-history-0327
duckdb-history-0328
duckdb-history-0329
duckdb-history-0330
duckdb-history-0331
duckdb-history-0332
duckdb-history-0333
duckdb-history-0334
duckdb-history-0335
duckdb-history-0336
duckdb-history-0337
duckdb-history-0338
duckdb-history-0339
duckdb-history-0340
duckdb-history-0341
duckdb-history-0342
duckdb-history-0343
duckdb-history-0344
duckdb-history-0345
duckdb-history-0346
duckdb-history-0347
duckdb-history-0348
duckdb-history-0349
duckdb-history-0350
duckdb-history-0351
duckdb-history-0352
duckdb-history-0353
duckdb-history-0354
duckdb-history-0355
duckdb-history-0356
duckdb-history-0357
duckdb-history-0358
duckdb-history-0359
duckdb-history-0360
duckdb-history-0361
duckdb-history-0362
duckdb-history-0363
duckdb-history-0364
duckdb-history-0365
duckdb-history-0366
duckdb-history-0367
duckdb-history-0368
duckdb-history-0369
duckdb-history-0370
duckdb-history-0371
duckdb-history-0372
duckdb-history-0373
duckdb-history-0374
duckdb-history-0375
duckdb-history-0376
duckdb-history-0377
duckdb-history-0378
duckdb-history-0379
duckdb-history-0380
duckdb-history-0381
duckdb-history-0382
duckdb-history-0383
duckdb-history-0384
duckdb-history-0385
duckdb-history-0386
duckdb-history-0387
duckdb-history-0388
duckdb-history-0389
duckdb-history-0390
duckdb-history-0391
duckdb-history-0392
duckdb-history-0393
duckdb-history-0394
duckdb-history-0395
duckdb-history-0396
duckdb-history-0397
duckdb-history-0398
duckdb-history-0399
duckdb-history-0400
duckdb-history-0401
duckdb-history-0402
duckdb-history-0403
duckdb-history-0404
duckdb-history-0405
duckdb-history-0406
duckdb-history-0407
duckdb-history-0408
duckdb-history-0409
duckdb-history-0410
duckdb-history-0411
duckdb-history-0412
duckdb-history-0413
duckdb-history-0414
duckdb-history-0415
duckdb-history-0416
duckdb-history-0417
duckdb-history-0418
duckdb-history-0419
duckdb-history-0420
duckdb-history-0421
duckdb-history-0422
duckdb-history-0423
duckdb-history-0424
duckdb-history-0425
duckdb-history-0426
duckdb-history-0427
duckdb-history-0428
duckdb-history-0429
duckdb-history-0430
duckdb-history-0431
duckdb-history-0432
duckdb-history-0433
duckdb-history-0434
duckdb-history-0435
duckdb-history-0436
duckdb-history-0437
duckdb-history-0438
duckdb-history-0439
duckdb-history-0440
duckdb-history-0441
duckdb-history-0442
duckdb-history-0443
duckdb-history-0444
duckdb-history-0445
duckdb-history-0446
duckdb-history-0447
duckdb-history-0448
duckdb-history-0449
duckdb-history-0450
duckdb-history-0451
duckdb-history-0452
duckdb-history-0453
duckdb-history-0454
duckdb-history-0455
duckdb-history-0456
duckdb-history-0457
duckdb-history-0458
duckdb-history-0459
duckdb-history-0460
duckdb-history-0461
duckdb-history-0462
duckdb-history-0463
duckdb-history-0464
duckdb-history-0465
duckdb-history-0466
duckdb-history-0467
duckdb-history-0468
duckdb-history-0469
duckdb-history-0470
duckdb-history-0471
duckdb-history-0472
duckdb-history-0473
duckdb-history-0474
duckdb-history-0475
duckdb-history-0476
duckdb-history-0477
duckdb-history-0478
duckdb-history-0479
duckdb-history-0480
duckdb-history-0481
duckdb-history-0482
duckdb-history-0483
duckdb-history-0484
duckdb-history-0485
duckdb-history-0486
duckdb-history-0487
duckdb-history-0488
duckdb-history-0489
duckdb-history-0490
duckdb-history-0491
duckdb-history-0492
duckdb-history-0493
duckdb-history-0494
duckdb-history-0495
duckdb-history-0496
duckdb-history-0497
duckdb-history-0498
duckdb-history-0499
duckdb-history-0500
duckdb-history-0501
duckdb-history-0502
duckdb-history-0503
duckdb-history-0504
duckdb-history-0505
duckdb-history-0506
duckdb-history-0507
duckdb-history-0508
```
