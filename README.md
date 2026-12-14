<p align="center"><img src="capybase_logo.png" alt="capybase" width="180"></p>

# capybase

A hybrid auto-rebase and conflict-resolution system for local
OpenAI-compatible LLM endpoints (llama-server, LM Studio, etc.). By default
it runs the complete rebase in an isolated candidate repository, combining
deterministic replay, resolution and validation with model-assisted
handling of the remaining hard cases. Successful candidates are retained
for explicit promotion; escalation discards the scratch and leaves the
source branch untouched. Supports **Python, Rust, and C/C++** with
language-appropriate compile verification.

Apache-2.0.

## Setup

### 1. Install

```bash
git clone <repo> && cd capybase
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"          # installs capybase + test/embedding deps
```

The diff core (`capybase._cdiff`) is a C extension built automatically during
install. It accelerates the histogram diff and character-level LCS ratio used
by the structural resolver and combination-search fitness. If the build succeeds, the `.so`
lands next to the package; if a C compiler is unavailable, capybase falls back
to a pure-Python implementation (correct, slower on large conflicts). After
pulling changes to `_cdiff.c`, rebuild:

```bash
pip install -e . --force-reinstall --no-build-isolation
```

### 2. Configure the endpoint

Runtime config lives in `capybase.toml` (a template ships in this repo; the
canonical location is `~/.config/capybase/`). Set at minimum:

```toml
[model]
base_url = "http://localhost:8080/v1"
api_key  = "sk-local"
model    = "chat"          # the id /v1/models reports
```

The config schema is versioned (`schema_version = 2`); older files migrate at
load with a notice. Feature activation is one-key-per-feature under
`[features]`; every key's effective value, source layer, and default is
inspectable:

```bash
capybase config explain --all            # every key + loader diagnostics
capybase config explain features.rag     # one key
```

### 3. Calibrate for your model

`max_tokens`, JSON-mode, context window, generation timeout, sample count, and
the prompt-rendering layout all depend on the model behind the endpoint.
Calibrate probes the live model and empirically discovers the best settings:

```bash
capybase calibrate              # probe + multi-fidelity epoch sweep → tuned profile
capybase calibrate --dry-run    # capabilities-only check, no profile written
capybase calibrate --list-tasks # show available task-family corpora
```

**How it works.** A multi-fidelity epoch search over 13 factors spanning
prompt-rendering and mechanism axes (full reference:
`docs/PROMPT_FACTORS.md`):

1. **Capability probe** — JSON success, thinking-chain length,
   instruction-following, and corpus correctness on a spot-check;
   near-perfect models exit early with defaults locked in.
2. **Epoch 1 (screening)** — a 16-run fractional-factorial design ranks
   which factors genuinely drive performance.
3. **Epoch 2 (refinement)** — full factorial on the top-3 factors plus
   survivors, on a larger corpus prefix.
4. **Epoch 3 (tie-breaker)** — the top-2 finalists on the full corpus;
   only when Epoch 2 couldn't separate them.

**Anytime halt.** Ctrl-C after the first completed evaluation returns the
best-so-far configuration and writes the profile — no lost work. Capability
signals drive which factors get screened; `--enable-factor` forces specific
ones. The profile lands in `~/.config/capybase/model_profile.json` (shared
across repos) and applies on every run when the model name matches. For
noise-robust calibration on thinking models, use `--calibrate-reps 3`
(majority vote across replicated evals).

### 4. (Optional) Calibrate embeddings RAG

If your endpoint serves `/v1/embeddings`, `capybase calibrate` detects it and
enables semantic retrieval. `capybase calibrate-embeddings` fits the similarity
floor for your model.

### 5. Provider configs for live runs (canonical endpoint mechanism)

No host, IP, or machine name is tracked in this repository. Live runners
(the `scripts/live_eval*.py` harnesses, `scripts/run-live-test.sh`) resolve
their endpoint exclusively through a **provider config** — a small JSON under
`~/.config/capybase/providers/` (outside any repo) that bundles the host+model
pair for the LLM, optionally a SEPARATE host+model for embeddings, and the
REQUIRED calibration profile:

```json
{
  "profile": "e2b",
  "llm":       { "base_url": "http://your-server:8086/v1", "model": "chat" },
  "embeddings": { "base_url": "http://your-server:8085/v1", "model": "embed" }
}
```

```bash
capybase provider list                    # what's configured
.venv/bin/python scripts/live_eval_realworld.py --provider <name> ...
CB_PROVIDER=<name> ./scripts/run-live-test.sh
```

Precedence per field: CLI flag → `CAPYBASE_*` env var → provider file.
Profiles carry NO host information. A profile normally applies only when
the model name matches; a provider config's explicit `profile` field is
the documented override that applies it to a different host or model
(visible in the run's journal). Running without a calibration profile is a
hard error, and nothing auto-creates or silently substitutes one. Full
reference — schema, refusal contract, reuse semantics, rerun recipes:
**[docs/PROVIDER_CONFIG.md](docs/PROVIDER_CONFIG.md)**.

**Repo hygiene hook.** `hooks/pre-commit` blocks commits that would introduce
IPv4 literals (non-loopback), `*.local` mDNS hostnames, or machine names into
tracked files. Enable it once per clone:

```bash
git config core.hooksPath hooks
```

## Use

### Safety-first rebase (isolated candidate architecture)

```bash
capybase check                       # git + LLM + tools ready? (no mutation)
capybase rebase --dry-run <target>   # rehearse in an isolated session scratch
capybase rebase <target>             # the WHOLE rebase on a candidate branch
capybase promote [--approve]         # land a RETAINED candidate (CAS onto the source)
capybase publish [--approve]         # publish a RETAINED candidate (lease-protected)
capybase status                      # read-only: latest session + backups
```

`promote` and `publish` act on a retained candidate from a prior
`capybase rebase` — run before one exists, they refuse with "no retained
successful candidate found".

**The default is candidate mode**: `capybase rebase <target>` never mutates
your branch — or your object store. The entire replay runs in an isolated
per-session repo that borrows this repository's objects (read-only) on a
candidate branch `capybase/candidate/<branch>@<ts>`, pinned at the pre-run
source OID; every object the run creates stays in that scratch. On success
the scratch plus an audit bundle (`.rebase-agent/candidates/<id>/` — journal,
prompts, accept reports, and a `session_state.json` recording the
source/target OIDs and config/profile/toolchain fingerprints) are retained;
`capybase status` shows the scratch path for inspection. On escalation the
scratch is simply deleted — your branch was never touched and your
repository's object database never saw the run — so the default mode does
not depend on abort-and-restore recovery, and no garbage is left behind.
Only `promote` brings the
candidate's commits into your repository (verifying the expected-OID CAS
first).

- When git conflicts, the patch-map rescue attempts one strict,
  mechanical adaptation before the resolver engages: if EVERY change
  in the commit maps uniquely to the target and each target region
  still matches the change's preimage (or already holds its
  postimage), the commit is materialized from that plan — no model,
  deterministic, fully recorded in the audit. Anything less falls
  through to the resolver unchanged. Default-ON and fail-open;
  `--no-patch-map` remains available for debugging and controlled
  comparisons.
  Beyond the strict whole-commit rescue, the correspondence engine also
  feeds the resolver: partially-mappable commits apply as mixed plans
  with an obligation ledger, unmapped or incompatible changes hand off
  to the resolver as residual input rather than aborting (nothing is
  silently dropped), and a fully-verified commit replay plan can land a
  commit without the resolver — any effect a plan cannot account for is
  classified residual, never silently satisfied.
  The source-to-target correspondence approach underlying this layer
  was inspired in part by **mpatch** (see
  [Research foundations and inspiration](#research-foundations-and-inspiration)).
  The layer's use of complementary mapping evidence beyond a single LCS
  result was influenced in part by **CodeMapper** (see
  [Research foundations and inspiration](#research-foundations-and-inspiration)).
- `--in-place` opts back into the legacy mode (the rebase runs on your
  checked-out branch; a backup branch `capybase/backup/<branch>@<ts>` is
  recorded first and escalation aborts back to the original HEAD).
- `--dry-run` stays the throwaway rehearsal (an isolated session scratch —
  discarded whole; the real repo's ODB is byte-untouched).
- `--fresh` forces a re-run even when a fingerprint-matching retained
  candidate exists (by default, an identical request — same OIDs, config,
  profile, toolchain — REUSES the already-tested candidate with zero model
  calls).
- `capybase promote` lands the candidate with
  `git update-ref <source> <candidate> <expected-source-oid>` — an atomic
  compare-and-swap that refuses on any drift (both OIDs named; never
  forces). `--checkout` also refreshes a clean checked-out tree.
- `capybase publish` (service mode) pushes the candidate with the EXPLICIT
  lease `--force-with-lease=<ref>:<expected-remote-oid>` — a remote that
  moved since the run refuses; never the implicit lease. Purely opt-in:
  nothing ever publishes on its own.

**Discarding a rebase (not promoting).** Your branch was never touched, so
there is nothing to roll back — run:

```bash
capybase clean          # --dry-run lists what would go, mutates nothing
```

This removes all retained Capybase refs, worktrees, sessions, audit
data, and unpromoted candidate state. Clean never expires reflogs and
never runs `git gc`: the deleted branches and worktrees already unpin
capybase's objects, so they become ordinary unreachable objects that
git's own maintenance reclaims after its normal grace period — in
default candidate mode, those speculative objects never entered the
repository's ODB in the first place; only legacy in-place activity can
leave them. That bound is deliberate — it
is what keeps your own recovery data safe (pre-amend, pre-reset, and
pre-rebase commits stay recoverable exactly as git guarantees) and it
removes any risk of racing a concurrent writer. Only promoted work
persists, as ordinary commits on your branch — so capybase can be run
an unlimited number of times; in default candidate mode, a clean in
between leaves nothing of capybase's behind.

It is crash- and reboot-safe: worktrees are recognized as capybase's from
any surviving signal (branch name, worktree path, or git's admin entry) —
a crashed run whose teardown never executed, or a reboot that wiped the
temp worktree, is cleaned completely. Git's in-progress markers are
handled without trusting them as truth: a crashed in-place run's rebase
that capybase's records attribute is aborted automatically (you never
started it); an un-attributable in-progress operation is refused by
default, and `--abort-in-progress` is your assertion that the state is
disposable residue (crash before records flushed, or markers inherited
by a copied directory). An ACTIVE run is never touched: a liveness lock
(pid + process start time + the repo path it runs in) detects it — a
copied directory inherits the original's lock, but the lock names the
original path, so the copy cleans while the original runs. Clean never
deletes or expires user refs, reflogs, or objects; recovery of a
Capybase-attributed interrupted in-place rebase may abort that
operation to restore the recorded original state. An already-clean
repo is a no-op; preview with `--dry-run`.

An escalated run has already cleaned up after itself (the scratch repo
is deleted — no candidate state remains to promote). After `promote`, the
imported result lives on your branch and the scratch is removed too unless
`--keep-ref` (which keeps the scratch as the record); the audit bundle
remains as the record of what landed — `capybase clean` removes it when
you no longer want the record.

**Acceptance is policy-driven.** A check that could not run is
recorded as UNKNOWN, never as a pass (missing toolchains lower trust —
reports say "NOT CHECKED", risk rises, and the acceptance tier degrades).
Each accepted step is graded (tier A: deterministic with all required
checks complete; tier B: model-assisted, or any required check UNKNOWN;
tier C: verifier disagreement) and tier
B/C candidates require your explicit `--approve` on promote/publish — the
review act.

When auto-resolution fails and a TTY is present, capybase drops into an
interactive menu (paste a resolution, edit the file, skip, or abort).
`--no-interactive` suppresses this for CI.

### Manual stepping

```bash
capybase inspect   # detect conflicts, write review bundle (no mutation)
capybase manual    # interactive: paste resolutions, validate, stage
capybase run       # full auto: resolve → test → continue
```

Every session writes a journal under `.rebase-agent/sessions/`. On escalation,
`final/review-bundle.md` explains why it stopped and how to resume. Beside
the journal, an evidence fabric records claims, observations, and typed
decisions (`claim_created` / `evidence_observed` / `decision_made`) under
typed, versioned policies. The evidence can be replayed and compared
offline and is also used by the evaluation and reporting tools.

> **`.rebase-agent/` is sensitive** — it stores prompts, conflict snippets,
> candidate resolutions, and file snapshots. It is in `.gitignore`; when
> running against other repos, confirm they ignore it too.

## Resolution mechanisms

Resolution uses a tiered portfolio of mechanisms. The adaptive scheduler
chooses among mechanisms that are eligible for the current resolution
state, generally preferring cheap deterministic proof and transformation
before more expensive deterministic analysis and model-assisted work. When
a mechanism changes the state, routing is evaluated again. Every candidate
still passes the same validation and acceptance policies regardless of how
it was produced.

1. **Structural resolver** (default on) — model-free rules for identical sides,
   one-sided changes, disjoint line edits, clean deletions, collection unions
   (list, dict, brace, insertion), C preprocessor directive dedup, token-level
   disjoint edits, entity-disjoint merges, refactoring-aware composition, and
   additive line-union for non-code files (markdown/prose: both sides added
   content — CHANGELOG-class merges resolve deterministically without a
   model call). Zero LLM calls.
2. **Source-derived candidate portfolio** (default on) — before invoking the
   model, five deterministic candidates are assembled from the exact source
   lines (current-only, replayed-only, both orders, shared+distinct) and
   validated through the full pipeline. When one passes, the conflict resolves
   with zero model calls.
3. **Whole-file fast path** (default on) — when one side rewrote the file
   wholesale (churn ratio ≥ 0.90 with dominant churn), its pristine
   merge-index stage file is taken directly. Files with few conflict units,
   and the mid-band variant (0.55–0.90 with ≥ 2.5× dominance), require an
   LLM subsumption adjudication first — the non-selected side may still
   contain changes that must be preserved. A failing build check rejects
   a whole-file choice that the selected side cannot survive, and a
   dominant-rewrite preservation check ensures that the final resolution
   does not discard the wholesale rewrite.
4. **Combination search** (default on) — enumerates order-preserving
   interleavings of the two sides for the best combination.
5. **Block-capture** (default on) — for large modify/delete conflicts: makes a
   keep/delete/escalate decision and splices the chosen side verbatim.
6. **LLM resolution** — the model handles states the deterministic
   mechanisms do not resolve, grounded in base + both sides + structural
   context + RAG few-shot. A rejected deterministic candidate may be
   supplied to the first model attempt together with its validation
   failure (default on); once the model produces its own candidate, that
   prior draft is no longer reused.
   For oversized files, a lightweight file skeleton (extracted entity names)
   gives the model global awareness the windowed conflict region can't provide.
   An empty first response falls back immediately to verified single-side
   candidates instead of spending further retries.
7. **Post-candidate obligation repair** (default on) — change-accounting
   derives what each side added that the LLM candidate dropped; a set of
   deterministic repair mechanisms restores it mechanically (no second
   model call): import-leaf union, deletion application, attribute/meta
   union, struct-field union, keyed-item union, anchor-based block
   insertion, and TOML manifest union. The collection-shaped repairs run
   one shared engine (`keyed_collection.py`) with per-construct codecs;
   each repair records which obligations it satisfies.
8. **Counterexample-guided repair (CEGIS)** — validation failures are fed
   back as counterexamples; the model re-resolves with the broken output
   and the specific failure, bounded by retry policy. Summaries of failed
   attempts are carried into subsequent retries so the model does not
   repeat the same repair.
9. **Deterministic repair** — a growing family of model-free repair
   mechanisms (gcc-diagnostic-driven repair — missing `;`, missing `}`,
   stray characters — side-consistency restore, brace/semicolon
   consensus, the python literal repairs, the symbol rename/deletion
   repairs derived from API evolution), each firing only on its own
   diagnostic trigger and
   re-validating before it may land. For C/C++, the compiler's own
   diagnostics drive the repair category.
   On merge-attributed gate failures, a bounded causal repair loop builds
   an impact graph, extracts related conflict clusters, and tries
   deterministic repairs — diagnostic-suggested substitution,
   edit-derived rename propagation, declaration injection, and
   evidence-gated transformation families — before the model repair
   task. Evolution relations mined from the participating branches feed
   hypotheses and transformation families; repeatedly successful
   transformations can be generalized and, after verification, promoted
   into reusable deterministic repair rules. This combination of fixed
   repair rules with branch-derived example transformations was
   influenced in part by **BuCoR** (see
   [Research foundations and inspiration](#research-foundations-and-inspiration)).

### Validation

Every accepted resolution passes through:

- **No conflict markers** left in the splice.
- **Exact splice scope** — the merge didn't bleed outside the conflict region.
- **Compile floor** — the fully-spliced file is compile-checked after every
  resolution. Python: `py_compile`. Rust: `cargo check` or `rustc`. C/C++: the
  project's own compile command — the file's `compile_commands.json` entry, or
  a whole-tree build (`make`/`cmake`) supplied as `[tests] pre_continue`. A
  C/C++ file with neither is refused: no compile command, no verdict. A single
  file compiled alone is a syntax check ahead of a build, never the answer to
  whether it builds in its project. Compiler gates compare errors
  against a pre-conflict baseline (a merge fails only on errors it
  introduces); when the delta cannot be determined, the gate abstains
  rather than failing the merge. This is causal differential
  validation: diagnostics are typed and compared as the causal delta
  between the pristine replay target and the candidate — the evidence
  that attributes a failing pre-continue build to the merge (or
  declines to). Non-code files (markdown,
  lockfiles, prose) are exempt from the structural compile gates; they are
  judged by marker-free-ness and content checks.
- **Test suite** (when `[tests] suite` is set) — the project's own suite is
  the second stage of the same gate: after the build, the suite runs, and
  a conflicted commit is continued only if it passes. When the build fails
  without evidence against the merge (a failure an advisory gate would
  carry the step through), the suite is what judges. Compile and link
  errors of the test targets and each failed test are fed to the repair
  chains as the build's errors are. The suite runs once per content.
- **Syntax / AST preservation** — the merge didn't drop unchanged structure.
- **Both-sides-represented** — a side's additions weren't silently dropped.
- **Verifier-model critic** (default on) — an LLM judge checks the resolution
  preserves both sides' semantic intent. Opt out with
  `features.llm_critic = false`.
- **Silent-resurrection detection** (default on) — after a clean rebase,
  compares the result against content the target branch deliberately deleted
  and flags any that came back.

### Semantic assurance

Eligible accepted resolutions can also be checked behaviorally using
probes executed against the original parent, the original replay, the
evolved target, and the candidate. Divergences can produce behavioral
obligations and concrete counterexamples. During the s29 evaluation this
check ran non-enforcing on 752 eligible flows; two cases would have been
rejected if semantic enforcement had been enabled (2/752, 0.27%).
Semantic enforcement remained disabled for s29. Probe support currently
covers Python, C/C++, and capability-gated PHP. Rust semantic probing is
currently disabled because single-file compilation is too noisy without
crate context. The behavioral framing and targeted-test perspective
behind this layer were influenced in part by **sMerge** (see
[Research foundations and inspiration](#research-foundations-and-inspiration)).

### Adaptive routing and evaluation

Capybase uses an adaptive scheduler rather than a fixed mechanism
sequence. A conservative rule-based policy controlled mechanism ordering
during the s29 evaluation; whenever a mechanism materially changed the
resolution state, scheduling was reconsidered. A separately trained
learned policy ranked the same eligible mechanisms in non-authoritative
evaluation mode. Selected inexpensive deterministic alternatives were
also tried against cloned state to measure what they would have done;
these trials could not affect the candidate. Candidate correctness and
acceptance remained governed by the normal evidence, validation, and
acceptance policies.

Each mechanism attempt records its outcome, changes in residual and
obligation counts, wall time, and any model or validation calls. These
journals support offline routing analysis, policy training, reporting,
and exact replay (`capybase policy-replay`, `capybase harvest-report` <!-- # readme-guard: allow -->).
As a reproducibility check, replaying the exact frozen learned-policy
snapshot reproduced all 18,225 recorded rankings from the s29
evaluation.

### Language support

**Python, Rust, and C/C++** are first-class — all get the full mechanism
portfolio, compile-checked verification, and deterministic repair. A
grammar-free abstract parser (no tree-sitter dependency) resolves the
enclosing AST node (`def`/`fn`/`impl`/`struct`) for entity-level merge context
across ~13 languages. For C/C++, a lightweight skeleton extractor
(`adapters/c_skeleton.py`) recovers top-level entity names (includes, macros,
typedefs, structs, function signatures, globals) via a depth-tracking token
scanner — no full parser — and feeds them into oversized-file prompts so the
model has global entity awareness. LSP diagnostics (`rust-analyzer`,
`pyright`) are available as a deeper check via
`validation.enable_lsp_diagnostics`.

C/C++ whole-tree builds are non-uniform (no single `cargo check` equivalent),
so the build command is user-supplied per repo via `[tests] pre_continue`
(e.g. `make -j4`, `cmake --build build`, `./configure && make`), or the repo's
`compile_commands.json` stands in for it. A rebase whose commits touch C/C++
files is refused before the repository is touched when no compile command
stands for one of them; `capybase rebase` names the files and the remedy. When
the build machinery itself dies (missing autotools macros, a broken toolchain),
no verdict is reached: a single-file parse still runs as a syntax check — it
reports a parse failure, and nothing more — and the candidate is held for
review rather than passed or failed on the infrastructure. Nothing else
excuses a failing build: its exit code is the verdict, and a tree the build
command cannot build — one whose build system is not there, or is not
configured — resolves nothing. Whether the command reaches the resolved
file is the project's own responsibility.

### Reasoning models

capybase is built for reasoning models (VibeThinker, DeepSeek-R1 style) that
emit long thinking chains. Three knobs matter:

- **`max_tokens`** — large enough for the reasoning chain + the JSON answer.
  Too low → `finish_reason=length` → empty resolution. Calibrate discovers this.
- **`generation_timeout_seconds`** — hard wall-clock cap on one attempt.
- **`request_timeout_seconds`** — per-read socket timeout.

## Research foundations and inspiration

Capybase's pre-conflict patch adaptation and correspondence work was
inspired in part by **mpatch**, introduced by Schultheiß et al. in
[*Decades of GNU Patch and Git Cherry-Pick: Can We Do Better?*](https://doi.org/10.1145/3744916.3764537)
The paper's source-to-target matching determines suitable change
locations when propagating a patch to an evolved target, rather than
relying only on traditional line numbers and surrounding patch context.
That approach directly motivated Capybase's decision to treat
**pre-conflict source-to-target correspondence as a first-class stage
of replay**.

In Capybase, the resulting patch-map layer uses source-to-target
correspondence when locating replayed changes and as evidence for replay
planning, transport, residual localization, and downstream deterministic
and model-assisted resolution. The correspondence layer has since grown
to cover additional mapping and replay cases, but mpatch was an
important foundation and inspiration for this part of the system.

- **CodeMapper** ([Hu & Pradel, ICSE 2026](https://doi.org/10.1145/3744916.3773267))
  further influenced the correspondence layer's treatment of code-region
  mapping as a distinct problem. CodeMapper combines complementary
  candidate-generation strategies — diff analysis, movement detection,
  and fragment search — before selecting corresponding target regions.
  This informed Capybase's use of complementary mapping evidence and its
  handling of moved or structurally changed regions.

- **BuCoR** ([Towqir et al., MSR 2026](https://doi.org/10.1145/3793302.3793347))
  combines predefined rule-based program transformations with
  transformations generalized from examples found in the participating
  branches. This influenced Capybase's combination of fixed deterministic
  repair rules with branch-derived evolution and repair transformations,
  particularly for build and API conflicts.

- **sMerge** ([Dong et al., ASE 2024](https://doi.org/10.1145/3691620.3694993))
  frames merge resolution in terms of program behavior and uses targeted
  test generation to distinguish behavioral outcomes. This perspective
  influenced Capybase's semantic-assurance work, including
  behavior-differentiating probes, behavioral obligations, and
  counterexample-guided validation.

## Status

Python, Rust, and C/C++ are supported end to end. The deterministic layers
(structural rules, source portfolio, combination search, whole-file
fast path, dominant-rewrite preservation, refactoring-aware merge,
post-candidate obligation repair, gcc-diagnostic repair) run model-free
before or instead of further LLM calls. The verifier-model critic is default-on. RAG
experience replay self-populates from accepted resolutions and is
enabled for normal runs, but disabled during evaluation (a seeded store
replays stale resolutions and breaks baseline comparability). Self-consistency is
available but disabled by default. In the s29 evaluation, semantic
assurance ran as a non-enforcing check and adaptive mechanism routing was
active: the learned routing policy remained non-authoritative, the
conservative rule-based scheduler was active, and existing validation and
acceptance policy retained authority over candidate correctness. As of
this release, semantic assurance remains non-enforcing, learned routing is
evaluation-only, and mechanism scheduling is controlled by the rule-based
policy.

### Results

#### Model and harness

All numbers were produced with **Google Gemma 4 E4B**, served by llama-server
on local hardware; both compared rounds used the same endpoint and the same
single-run protocol (every case once — no majority reruns). The s29
selection: the 1,502-case corpus − 50 ClickHouse cases (storage-constrained)
− 179 cases previously used in earlier evaluation rounds = **1,273 launched**;
five launches were excluded at load time — four exceeding the harness's
conflict-marker size limit (original conflict-marker text over 1 MiB), one
excluded as the corpus's empty-oracle defect — leaving **1,268 completed
runs**; seven
resolved cleanly on replay and were excluded from the real-conflict
denominator, giving the **1,261-case real-conflict set** in the tables
below. The round ran under a fixed evaluation configuration with
counterfactual evaluation enabled — code commit `5ea57f7`, a frozen
learned-routing snapshot, and no within-run retraining or configuration
changes — for 30.2 hours of summed case time over a ~34.5-hour span. After
the run, replaying the exact frozen learned-policy snapshot reproduced all
18,225 recorded rankings exactly. A mid-run storage-pressure interruption
was recovered by moving worktrees off tmpfs; affected cases were rerun.

#### Current Results (s29)

Per the denominator chain above: 1,268 completed runs, 7 resolved cleanly
on replay, **1,261 real-conflict cases**. The round ran under the fixed
s29 evaluation configuration described above, with no within-run
configuration or policy changes. The number of accepted resolutions
whose final candidate descended from model output decreased slightly on
the paired set, from 116 to 105. The model participated somewhere in
788/1,268 runs (62%); 710 used the model for conflict resolution and 214
for comment reconciliation; these categories overlap.

| lang | cases | PASS | WORKING | era-dead | gate-unavail. | PASS % | adj % | P+W adj % |
|------|-------|------|---------|----------|---------------|--------|-------|-----------|
| c | 432 | 407 | 4 | 0 | 7 | 94.2% | 95.8% | 96.7% |
| cpp | 402 | 342 | 7 | 0 | 17 | 85.1% | 88.8% | 90.6% |
| python | 199 | 189 | 2 | 0 | 1 | 95.0% | 95.5% | 96.5% |
| rust | 228 | 211 | 3 | 3 | 1 | 92.5% | 94.2% | 95.5% |
| **total** | **1261** | **1149** | **16** | **3** | **26** | **91.1%** | **93.3%** | **94.6%** |

Two verdict classes are environmental rather than resolver failures; both
are excluded from the adjusted denominators:

- **era-dead** (3 rows, all rust — polars, sea-orm, tikv): both sides and
  the human oracle fail the current toolchain identically — the case
  cannot pass under the current toolchain. On this same cohort the prior
  round held 34; the toolchain moved between the rounds (see the
  comparison below).
- **gate-unavailable** (26 rows): the oracle fails the same whole-file gate
  the merge faced — 13 DuckDB cases and 5 Redis cases where the historical
  header/toolchain state prevents the oracle from passing the same gate, 3
  PrusaSlicer macro-heavy files, and scattered singles.

C++ remains the hardest headline cohort. Its remaining failures are
predominantly substantive resolution cases rather than era-dead exclusions,
including difficult DuckDB parser/template interactions and macro-heavy
PrusaSlicer GUI conflicts.

##### Mechanism measurements

The table below reports outcomes conditional on a mechanism actually being
attempted. Mechanisms run on different problem populations, so these solve
rates are not directly comparable as global efficacy estimates. They are
nevertheless useful together with cost and contribution data for adaptive
routing. "Solved" means the mechanism resolved the problem state it was
invoked on; it does not mean that the mechanism alone accounts
for the final accepted rebase. Mechanism names correspond to stable
resolver families; detailed definitions are documented in
[docs/deterministic-resolution.md](docs/deterministic-resolution.md).

Measured over the s29 evaluation's 18,081 journaled mechanism attempts — a
directly measured attempt-level view:

| mechanism | attempts | solved per attempt | median wall time |
|---|---:|---:|---:|
| LLM | 367 | 94.9% | 31.4 s |
| source candidate portfolio | 1,029 | 58.6% | 15 ms |
| structural resolve | 1,903 | 45.2% | 38 ms |
| combination search | 1,335 | 18.3% | 2 ms |
| edit-pattern reuse | 2,059 | 7.6% | <1 ms |
| docs union | 1,071 | 2.4% | <1 ms |
| step-shape reuse | 2,109 | 2.4% | <1 ms |
| empty side fragment | 1,280 | 2.0% | <1 ms |
| block capture | 1,040 | 1.2% | <1 ms |
| test-gated side picker | 1,040 | 0.1% | <1 ms |
| list union | 1,042 | 0.1% | <1 ms |
| exact-history reuse | 1,903 | 0.05% | <1 ms |
| generated file side | 1,903 | 0.05% | <1 ms |

This cost difference is why adaptive routing considers both success rate
and execution cost: the LLM's 31.4 s median wall against the source
portfolio's 15 ms at a 58.6% solve rate.

#### vs Prior round (s29 vs s28)

Both rounds are paired on the same 1,261 real-conflict cases — identical
case IDs, identical fixtures. The two rounds used the same model endpoint
and the same single-run evaluation protocol. s29 also includes active
resolver and orchestration changes, including replay planning and partial
transport, causal differential validation and causal repair, and
conservative adaptive mechanism scheduling; the learned routing policy
and semantic enforcement remained non-authoritative during evaluation.
The paired comparison therefore measures the end-to-end system
across the two snapshots, not the isolated effect of any single mechanism.
Environment and toolchain drift also materially affected several result
classes.

On the paired set, raw PASS increased from 1,129/1,261 (89.5%) to
1,149/1,261 (91.1%), with 1,097 cases passing in both rounds.

| lang | round | PASS | WORKING | era-dead | gate-unavail. | P+W adj % |
|------|-------|------|---------|----------|---------------|-----------|
| c | s28 → s29 | 415 → 407 | 5 → 4 | 0 → 0 | 9 → 7 | 99.3% → 96.7% |
| cpp | s28 → s29 | 343 → 342 | 14 → 7 | 0 → 0 | 15 → 17 | 92.2% → 90.6% |
| python | s28 → s29 | 189 → 189 | 2 → 2 | 0 → 0 | 0 → 1 | 96.0% → 96.5% |
| rust | s28 → s29 | 182 → 211 | 4 → 3 | 34 → 3 | 1 → 1 | 96.4% → 95.5% |
| **total** | s28 → s29 | **1129 → 1149** | **25 → 16** | **34 → 3** | **25 → 26** | **96.0% → 94.6%** |

Adjusted percentages are useful for describing each run after removing
known environmental exclusions, but changes in the excluded population mean
their round-to-round delta should not be read as a pure resolver-quality
delta. Rust is the concrete example: it gained 29 PASS cases while its
P+W adj % went 96.4% → 95.5%, because its previously-excluded era-dead
cases (34) largely converted to passes, shrinking the excluded base the
adjusted rate divides by.

The largest shift was environmental: the number of era-dead Rust cases
fell from 34 to 3 between the rounds (the tikv and polars cases now
build under the current toolchain — toolchain drift, not a resolver
change; Rust PASS % went 79.8% → 92.5%). Offsetting those gains, 32
previously passing cases moved out of PASS — 8 DuckDB cases escalated
after candidate-induced compiler failures were attributed to the merge,
6 php cases lost to the libtool-version environment, and 7 PASS →
gate-unavailable transitions — while 23 more moved to PASS beyond the
era cases (PHP cases previously classified as gate-unavailable returning
to PASS, prior escalations resolving, and WORKING → PASS transitions).

#### Verdicts and metrics

**PASS** = marker-free, passes the compile/structural gate, and matches
the human resolution at token similarity ≥ 0.90.
**WORKING** = marker-free, compiles, and preserves both sides' intent,
but diverges from the human resolution below the PASS bar.
**NEAR_MATCH** = valid resolution at token similarity 0.80–0.90.
**ORACLE_DIVERGENT** = an otherwise valid resolution with token similarity
below 0.80, or a marker/compile failure that was not escalated.
**ESCALATE** = the resolver stopped safely and asks for a human:
refusal, budget exhaustion, or a gate it could not repair.
**era-dead** = both sides and the human oracle fail the current
toolchain identically — the case cannot pass under the current toolchain,
an environmental rather than resolver failure (verdict ESCALATE_TOOLCHAIN).
**PASS %** = PASS / cases.
**adj %** = PASS / (cases − era-dead − GATE_UNAVAILABLE).
**P+W adj %** = (PASS + WORKING) / (cases − era-dead −
GATE_UNAVAILABLE) — the graded-success rate.

## Test suites

Three tiers, deliberately separated by dependency and execution model.
Anything needing fetched data is not in pytest; anything making
model calls is not in the corpus suite. Deterministic-only coverage
belongs in unit or corpus tests; live-eval is reserved for end-to-end
runs that exercise the model and full orchestrator.

| | pytest (unit) | corpus-tests | live-eval |
|---|---|---|---|
| **What it runs** | unit tests for every mechanism: parsers, verifiers, repair mechanisms, orchestrator flows (mocked gates) | the historical human merge (oracle) through the real verification floors: `py_compile`, `gcc -fsyntax-only`, `cargo check` in a per-case git worktree | the full orchestrator on real conflicts — actual model calls, full pipeline; optional repeated non-PASS evaluation for noise analysis |
| **Data** | self-contained fixtures; nothing external fetched | real downloaded repos, processed and extracted (fetch script below) | the same real repos |
| **Model calls** | never | never (deterministic) | yes — through the provider config + calibration profile |
| **Entry point** | `pytest tests/ -n 6` | `./corpus/run.sh [python\|rust\|all]` | `scripts/live_eval_realworld.py --provider NAME` |
| **Wall time** | ~45 s on the current suite (6 workers) | minutes (own runner — never pytest) | hours |
| **Purpose** | the per-change regression gate | validates the verifier + the corpus oracle against real-world conflict shapes | end-to-end evaluation used for published README results |

After clone and build (`.venv` created per Setup above):

```bash
# 1. unit — always runnable, no prerequisites
.venv/bin/python -m pytest tests/ -q -n 6

# 2. corpus — one-time fetch (~325MB+ archives; licenses require
#    attribution, not redistribution — everything fetched is gitignored)
.venv/bin/python scripts/fetch_mergeconflict_datasets.py --language python --limit 50
./corpus/run.sh python        # or rust, or all

# 3. live-eval — requires a provider + calibration profile (Setup steps
#    3 and 5); a run without one is an error, by design.
#    Optional stability mode for development runs: add --repeat-nonpass 3.
#    Published s29 results used the single-run protocol described in
#    Results.
.venv/bin/python scripts/live_eval_realworld.py --provider my-provider \
    --out /tmp/results.json --preserve-flights /tmp/flights
```

### Corpus

The corpus is **non-git-resolvable conflicts** — cases where git's own
three-way merge leaves markers; anything git resolves cleanly is not a
resolution problem. 1,502 cases are mined from upstream histories,
each carrying both sides, the merge base, and the actual human
resolution as the oracle: Python (cython 150, scikit-learn 56, zenodo
100, flask 10, requests 1; 317), C (php 150, sqlite 133, libuv 101,
redis 55, json-c 17; 456), C/C++ (prusaslicer 150, duckdb 150,
protobuf 73, clickhouse 50, nlohmann-json 38, fmt 6; 467), Rust (tokio
118, tikv 41, axum 38, sea-orm 29, polars 27, clap 5, serde 4; 262).
17 cases resolve cleanly on replay and are excluded at run time; one
empty-oracle case is skipped. Earlier per-language censuses and
methodology notes live in `docs/eval-results-tracker.md` and the
archived evaluation notes.

## References

Dong, J., Sun, J., Lin, Y., Zhang, Y., Ma, M., Dong, J. S., & Hao, D.
(2024). *Revisiting the Conflict-Resolving Problem from a Semantic
Perspective*. In *Proceedings of the 39th IEEE/ACM International
Conference on Automated Software Engineering, ASE 2024* (pp. 141–152).
Association for Computing Machinery. https://doi.org/10.1145/3691620.3694993

Hu, H., & Pradel, M. (2026). *CodeMapper: A Language-Agnostic Approach to
Mapping Code Regions Across Commits*. In *Proceedings - 2026 IEEE/ACM 48th
International Conference on Software Engineering, ICSE 2026*
(pp. 2287–2298). Association for Computing Machinery.
https://doi.org/10.1145/3744916.3773267

Schultheiß, A., Boll, A., Bittner, P. M., Greiner, S., Thüm, T., &
Kehrer, T. (2026). *Decades of GNU Patch and Git Cherry-Pick: Can We
Do Better?* In *Proceedings - 2026 IEEE/ACM 48th International
Conference on Software Engineering, ICSE 2026* (pp. 2174–2185).
Association for Computing Machinery. https://doi.org/10.1145/3744916.3764537

Towqir, S. S., He, F., Mytkowicz, T., & Meng, N. (2026). *Combining
Example-Based and Rule-Based Program Transformations to Resolve Build
Conflicts*. In *Proceedings of the 23rd International Conference on Mining
Software Repositories, MSR 2026* (pp. 158–168). Association for Computing
Machinery. https://doi.org/10.1145/3793302.3793347
