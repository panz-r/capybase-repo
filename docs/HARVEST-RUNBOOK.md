# The harvest runbook — the promoted evaluation, end to end

The harvest (the corpus-wide evaluation over `extracted-testdata/realworld`)
is one command to launch, one command to fold. This page is the public
runbook; the implementation lives in `scripts/harvest_launch.sh`,
`scripts/harvest_preflight.py`, `scripts/corpus_manifest.py`, and
`scripts/harvest_analysis.py`.

## The launch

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
   refusal and the launch stops.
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

- **/tmp inodes** are the launch's scarcest resource. Development gates no
  longer drain them (pytest's basetemp lives on `/var/tmp`), but
  concurrent sessions do — the preflight names the shortfall before a
  single case runs.
- **Resumed rows** from a pre-stamp run carry no stamp, visibly; they
  still fold when their fingerprint verifies.
- The `--case` flag selects exact ids for targeted reruns;
  `--skip-existing` resumes past a partial run.
