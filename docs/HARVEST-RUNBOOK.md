# The harvest runbook — the promoted evaluation, end to end

The harvest (the corpus-wide evaluation over `extracted-testdata/realworld`)
is one command to launch, one command to fold. This page is the public
runbook; the implementation lives in `scripts/harvest_launch.sh`,
`scripts/harvest_preflight.py`, `scripts/corpus_manifest.py`, and
`scripts/harvest_analysis.py`.

## The launch

A trial is a fresh run: it reads nothing from an earlier trial. Start one
with the trial launcher, which gives every trial a directory of its own:

```bash
scripts/launch_trial.sh <provider> [harness args...]        # a new trial
scripts/launch_trial.sh --resume <trial-dir>                # continue one
```

The directory (`/var/tmp/capybase-trials/<trial id>/` by default; `TRIAL_ROOT`
and `TRIAL_ID` override) holds that trial's `results.json`, `flights/`,
`worktrees/`, scratch (`tmp/`), probe memo, `log.txt` and `launch.json` — the
provider, the arguments and the commit the trial was launched with. `--resume`
replays that record with `--skip-existing`, so a trial continued after an
interruption cannot acquire another selection. `--out`, `--preserve-flights`,
`--skip-existing` and `--trial-id` are the launcher's and are refused as
arguments. `DRY_RUN=1` prints the launch. The preflight runs first; a refused
launch creates nothing.

The trial program holds the same rule however it is launched. Every results
row carries its trial id and the verdict rule it was graded under; a run
never overwrites a results file that holds rows, appends only to its own
trial's file under the same rule, shares a flights directory only with its own
trial, and keeps its toolchain-probe memo beside its results instead of in a
file every run shared. A refusal exits 2 and names the file. When the rule
that decides a verdict changes, `VERDICT_LAW` in
`scripts/live_eval_realworld.py` changes with it: rows graded under the old
rule are neither resumed nor counted beside the new.

The harvest wrapper chooses its own results path:

```bash
scripts/harvest_launch.sh <provider> --preserve-flights <flights-dir> \
    --skip-existing [--case CASE_ID ...] [--out RESULTS.json]
```

The wrapper, in order:

1. **The preflight** — the launch conditions checked in one place, zero
   model calls: /tmp headroom (**both** ≥10G space and ≥100k free inodes —
   the observed failure class was 100% inodes), the corpus manifest
   (fail-fast: a corrupt case file refuses at launch, named), the provider
   resolution (the sanctioned check via `resolve_provider` — host, model,
   and the *required* calibration profile; never an ad-hoc endpoint probe),
   the toolchain version record, and the out path's writability (the run's
   own `--out` is forwarded, both argument forms). Any failure is a named
   refusal and the launch stops — with one exception: **available memory**
   is recorded (`[WAIT]` when the machine is under the floor) and never
   refuses. A machine under the floor does not stop a launch; the run waits,
   at each step, until the floor is met.
2. **The full-corpus env** — `CAPYBASE_SKIP_SIZE_GUARD=1`, set deliberately
   and visibly. The size guard exists because a full-corpus run without it
   can silently execute a subset (the shard-4 incident: 80/167 cases ran,
   exit 0, looked complete).
3. `exec` the live harness with the passthrough arguments.

`DRY_RUN=1` prints the exec line without launching.

## What the rows carry

Every results row carries the **corpus manifest stamp** and its case's
**content fingerprint** (set at all three row-construction sites — the
normal path, the harness-error row, and the timeout row; a corrupt corpus
refuses at startup, before any case runs). These are the analysis join's
verification keys: case identity is verified by fingerprint, never trusted
from the id alone.

Every row also carries its **trial id** and the **verdict rule** it was
graded under (`trial_id`, `verdict_law`), set where the manifest stamp is.
They are what tells two trials' rows apart when results files meet: rows of
one rule are never summed with rows of another.

## The fold (post-run, one command)

```bash
# before the run (the denominators, the strata, the s29 baseline):
python scripts/harvest_analysis.py \
    --paired-intersection <s29-results.json> \
    --v2-manifest <corpus-manifest.json> [--json report.json]

# after the run (adds the fingerprint-verified s30 fold):
python scripts/harvest_analysis.py \
    --paired-intersection <s29-results.json> \
    --v2-manifest <corpus-manifest.json> \
    --s30-results <run-results.json> [--json report.json]
```

The second command produces the whole measurement contract in one
output (the first produces everything except the s30 fold):

- **The three named denominators** — the s29 run | the intersection | the
  v2 total (plus the s29-only count: cases the corpus dropped, named,
  never silent).
- **The strata** — every v2 case is `paired` or `first-exposure`; the
  v2-only cases are a *separate* stratum, never folded into the paired
  verdicts.
- **The paired baseline** — the s29 verdict/similarity distributions over
  the intersection (the numbers the fresh run compares against).
- **The s30 fold** — the fresh rows joined against that baseline,
  fingerprint-verified. Every way a row can fail to fold is named:
  `stamp_mismatch` (a row from a different corpus state),
  `fingerprint_mismatch` (content drift), `unverified` (no fingerprint at
  all — the pre-stamp artifact shape), `not_in_corpus` (the run's corpus
  has since moved). The verdict-shift table and the mean similarity delta
  cover the intersection; the first-exposure stratum is counted
  separately.

## The corpus manifest

```bash
python scripts/corpus_manifest.py extracted-testdata/realworld \
    [--version v2] [--json manifest.json]
python scripts/corpus_manifest.py extracted-testdata/realworld \
    --verify manifest.json     # the drift refusal (exit 1)
```

The manifest is the stable-ID + content-fingerprint record; its stamp
(`v2@<manifest-sha>`) is what the results rows carry. `--verify` names
every missing/changed/added case — the drift doctrine: corpus corruption
refuses loudly, never silently skips (a skipped case would silently shrink
every denominator).

## Operational notes

- **Memory is waited for, not refused.** The floor is 7 GB available
  (`capybase.memory_floor`; `CAPYBASE_MEM_MIN_AVAILABLE_GB` moves it for a
  seat that must not depend on the host's load). Before each case the
  harness reads the available memory and, under the floor, waits — a line
  when the wait starts, one every five minutes, one when it ends — so a
  long run shares the machine with other work. The wait stands before a
  case and never inside one: a case's wall-clock cap counts none of it.
- **/tmp inodes** are the launch's scarcest resource. Development gates no
  longer drain them (pytest's basetemp lives on `/var/tmp`), but
  concurrent sessions do — the preflight names the shortfall before a
  single case runs.
- **Resumed rows** from a pre-stamp run carry no stamp, visibly; they
  still fold when their fingerprint verifies.
- The `--case` flag selects exact ids for targeted reruns;
  `--skip-existing` continues the trial that wrote `--out`, skipping the cases
  already in it.
- **The session's gate is the build, then the registered suite.** The build
  gets 1800 seconds for the C and C++ families
  (`CAPYBASE_BUILD_GATE_TIMEOUT` overrides it); the suite gets its family's
  registered budget. The suite runs once per content the session judges, so
  a case the repair chains work on pays a suite run for each repaired
  candidate. At scoring the session's verdict on the same content stands;
  the suite runs there only on content the session never gated. A case's
  wall must hold all of that — a tree with a long suite needs
  `--case-timeout 7200` or more.
- **A case is admitted only when its family's suite is registered**: a
  test-suite command and the success line that proves a green run of it, in
  `corpus/_realworld_build.py` (`C_TEST_COMMANDS`, `C_TEST_OK`), with the set
  of registered families pinned in `tests/test_corpus_registration.py`. A
  named case of any other family is refused at launch, with its family and
  count; a draw leaves such cases out and says so. A command is entered only
  after its suite has passed on a pristine tree on this machine, through the
  trial program's own path.
