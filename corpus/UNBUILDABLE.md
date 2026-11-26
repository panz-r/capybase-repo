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

Exclusion does NOT delete the case JSONs: the corpus record and the
mint history stay; only eval inclusion is revoked.

Four classes, one eval disposition (the class distinction stays
recorded — class B is revisitable if the materialization improves, and
class D if the family's registered suite changes):

## Class A — genuinely unbuildable upstream (50 cases)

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

## axum-history: the 14 of its 17 that do not pass

(2026-11-26.) One case of each of the family's 6 merge commits was given the
registered suite, cargo test over the workspace with its examples. One
passes, 3 cases: `axum-history-0002`, `-0004` and `-0005`.

### The tree builds, and the suite cannot pass on it here (class D) — 14 cases

- `axum-history-0011` (merge `b1ef45469b`, 2025-11-14), `axum-history-0013`
  (merge `68320009fb`, 2025-11-14) and `axum-history-0019` through
  `axum-history-0022`, `axum-history-0025` and `axum-history-0026` (merge
  `f791ec3879`, 2025-09-28): the workspace's `example-diesel-postgres` links
  against PostgreSQL's client library, and this machine has none (`rust-lld:
  error: unable to find library -lpq`). The build stops there, before any
  test runs. **Open:** with the library installed (`libpq-dev`) these can be
  measured.
- `axum-history-0029` (merge `17016d6dd6`, 2024-11-16) and
  `axum-history-0032` through `axum-history-0036` (merge `dee0985dfb`,
  2024-11-14): the trees carry no lock file. One example of the workspace
  asks for `axum-server 0.6`, and that crate does not compile against
  today's `hyper` 1.13: the trait bound `...::BodyData: Buf` is not
  satisfied in its `server.rs`.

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
# axum-history: the 14 that do not pass (see above)
axum-history-0011
axum-history-0013
axum-history-0019
axum-history-0020
axum-history-0021
axum-history-0022
axum-history-0025
axum-history-0026
axum-history-0029
axum-history-0032
axum-history-0033
axum-history-0034
axum-history-0035
axum-history-0036
```
