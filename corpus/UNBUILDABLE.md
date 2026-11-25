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

Three classes, one eval disposition (the class distinction stays
recorded — class B is revisitable if the materialization improves):

## Class A — genuinely unbuildable upstream (2 cases)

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

## Class B — harness era-mix, not the corpus (5 cases)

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
```
