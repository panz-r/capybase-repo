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

## Class A — genuinely unbuildable upstream (15 cases)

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
```
