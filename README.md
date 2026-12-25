<p align="center"><img src="capybase_logo.png" alt="capybase" width="180"></p>

# capybase

A hybrid auto-rebase and conflict-resolution system for local
OpenAI-compatible LLM endpoints (llama-server, LM Studio, etc.). By default
it runs the complete rebase in an isolated candidate repository, combining
deterministic replay, resolution and validation with bounded model-assisted
decisions and generative resolution of the remaining hard cases. Successful
candidates are retained for explicit promotion; escalation discards the
scratch and leaves the source branch untouched. Supports **Python, Rust,
and C/C++** with language-appropriate compile verification.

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
across repos) and applies on every run when the model name matches; a
profile can also be a named file (`model_profile.<name>.json`), which a
provider config selects explicitly (step 5). For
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
  "llm":        { "base_url": "http://your-server:8086/v1", "model": "chat" },
  "embeddings": { "base_url": "http://your-server:8085/v1", "model": "embed" },
  "systemone":  { "base_url": "http://your-server:8087/v1", "model": "decision" }
}
```

```bash
capybase provider list                    # what's configured
.venv/bin/python scripts/live_eval_realworld.py --provider <name> ...
CB_PROVIDER=<name> ./scripts/run-live-test.sh
```

The optional `systemone` entry specifies the decision endpoint's base URL and
model name. The service responds at `/systemone` relative to the configured base
URL. An optional API key can be supplied directly or through an environment
variable. Requests are limited to 16 options, 12 context items and 6,000
characters, with budgets of 8 questions per conflict unit and 200 per session.
A circuit breaker opens after 5 failures. `scripts/systemone_probe.py` measures
endpoint latency and limits.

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

### 6. Project build and test suite

A project's build and test commands are configured per repository in
`capybase.toml`. The suite is optional; a compile command for C/C++ is not,
and a rebase that touches C/C++ files without one is refused (see
[Language support](#language-support)). The build command is one program
with its arguments, run without a shell, in the candidate worktree — a fresh
checkout of the tracked files, where a build directory left in the main
checkout does not exist. A CMake project therefore builds through a script it
tracks, such as one that runs `cmake -S . -B build` and then
`cmake --build build`. The suite runs in a shell after the build.

```toml
[tests]
pre_continue = "./build.sh"       # before each `git rebase --continue`;
                                  # for C/C++, also the compile floor's
                                  # command for each resolved file
suite = "ctest --test-dir build"  # the project's own test suite
# A line a passing run prints (regular expression); unset, the exit code
# alone decides. suite_timeout_seconds (default 1800) bounds a run.
# suite_ok = "100% tests passed"
```

Without `suite`, the build command alone gates each step.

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
  through to the resolver unchanged. The rescue is enabled by default and
  fails open; `--no-patch-map` remains available for debugging and controlled
  comparisons. Beyond the strict whole-commit rescue, the correspondence engine
  also feeds the resolver: partially-mappable commits apply as mixed plans
  with an obligation ledger, unmapped or incompatible changes hand off to the
  resolver as residual input rather than aborting
  (no change is discarded silently), and a fully-verified commit replay plan can
  land a commit without the resolver — any effect a plan cannot account
  for is classified residual, never silently satisfied.
  The source-to-target correspondence approach underlying this
  layer was inspired in part by **mpatch** (see
  [Research foundations and inspiration](#research-foundations-and-inspiration)).
  The layer's use of complementary mapping evidence beyond a single LCS result
  was influenced in part by **CodeMapper** (see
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

**Acceptance is policy-driven.** Inside the candidate repository, the
mandatory checks and the risk policy decide whether a resolution is applied,
and the build and test gate whether the step continues. Promotion into your
repository is a separate decision: the acceptance policy grades each
accepted step from the mechanism class of its content, its validation
evidence and the step's test result, and a series carries its
strictest grade.

- Tier A: every unit an exact reuse or a structure-preserving resolution,
  and all required checks complete.
- Tier B: any other resolution, or any required check UNKNOWN.
- Tier C: a defect found on an accepted candidate, a failed test gate, or
  verifier disagreement.

A check that could not run is recorded as UNKNOWN, never as a pass (missing
toolchains lower trust — reports say "NOT CHECKED", risk rises, and the
acceptance tier degrades). `capybase promote` and `capybase publish` land a
tier A candidate when you invoke them, and a tier B or C candidate only
with your explicit `--approve`. A SystemOne decision is not an input
to acceptance grading.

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
before more expensive deterministic analysis and model-assisted work.
When a mechanism changes the state, routing is evaluated again.

Resolution combines three complementary kinds of computation.
*Deterministic computation* — correspondence, transformation, repair and
verification — resolves many conflicts without a model. A
deterministically generated candidate is not final: a later build or test
failure can lead the resolver to reconsider the original conflict, guided by
the failed candidate and its validation evidence. *Generative inference*
constructs and repairs code when the deterministic mechanisms are
insufficient. *Model-assisted decision-making* chooses among alternatives,
classifies evidence and assesses hypotheses without producing code.

Constructing a candidate and judging it are separate responsibilities. A
mechanism can combine deterministic construction with model-assisted
assessment, and every candidate, however it was produced, is subject to the
same validation and acceptance policies. Block capture splices
source-derived content but asks a model which side to keep; the
verifier-model critic can judge a candidate that combination search
assembled without a model. These assessments, like the whole-file fast
path's subsumption adjudication, use the generative endpoint. s30 added a
separate decision interface for model-assisted assessment, the SystemOne
endpoint (item 10).

1. **Structural resolver** (default on) — model-free rules for identical sides,
   one-sided changes, disjoint line edits, clean deletions, collection unions
   (list, dict, brace, insertion), a union of two partial constructs completed
   by the lines following the conflict (two option blocks that each close with
   `#endif`, two conflicting versions that each close with `}`), C preprocessor
   directive dedup, token-level disjoint edits, entity-disjoint merges,
   refactoring-aware composition, and additive line-union for non-code files
   (markdown/prose: both sides added content — CHANGELOG-class merges resolve
   deterministically without a model call).
2. **Source-derived candidate portfolio** (default on) — before invoking the
   model, five deterministic candidates are assembled from the exact source
   lines (current-only, replayed-only, both orders, shared+distinct) and
   validated through the full pipeline. When one passes, the conflict resolves
   with zero model calls. When the build or the test suite later fails on
   a side that the portfolio selected, the conflict is reconsidered with
   the validation failure as evidence. Two alternatives are tried under
   the same build-and-suite gate: the other side, substituted without a
   model, and a bounded model-generated merge of the units that were
   taken from one side, with the failing stage's diagnostic supplied.
   The model-generated merge is declined if it merely reproduces one
   side or does not parse.
3. **Whole-file fast path** (default on) — when one side rewrote the file
   wholesale (churn ratio ≥ 0.90 with dominant churn), its pristine
   merge-index stage file is taken directly. Files with few conflict units and
   the mid-band variant (0.55–0.90 with ≥ 2.5× dominance) require prior LLM
   subsumption adjudication: the non-selected side may still contain changes
   that must be preserved. A whole-file choice that fails the build check is
   rejected, and a dominant-rewrite preservation check ensures that the final
   resolution does not discard the wholesale rewrite.
4. **Combination search** (default on) — enumerates order-preserving
   interleavings of the two sides to find the best combination. When the test
   suite rejects a deterministically derived composition, the conflict unit is
   reconsidered in its full context, with the test failure as a counterexample.
5. **Block-capture** (default on) — for large modify/delete conflicts, presents
   a block summary to the model for a keep/delete/escalate decision and splices
   the chosen side verbatim.
6. **LLM resolution** — the model handles states unresolved by deterministic
   mechanisms, using the base, both sides, structural context and RAG few-shot
   examples. A rejected deterministic candidate may be supplied to the first
   model attempt together with its validation failure (default on); once the
   model produces its own candidate, that prior draft is no longer reused. For
   oversized files, a lightweight file skeleton (extracted entity names)
   provides global context beyond the windowed conflict region. An empty first
   response triggers immediate fallback to verified single-side candidates.
7. **Post-candidate obligation repair** (default on) — change-accounting
   identifies additions from either side omitted by the LLM candidate;
   deterministic repair mechanisms restore them without a second model call:
   import-leaf union, deletion application, attribute/meta union, struct-field
   union, keyed-item union, anchor-based block insertion, and TOML manifest
   union. The collection-shaped repairs share an engine (`keyed_collection.py`)
   with per-construct codecs; each repair records which
   obligations it satisfies.
8. **Counterexample-guided repair (CEGIS)** — validation failures are fed back
   as counterexamples: the model re-resolves the conflict given the rejected
   candidate and the specific failure, within the bounds of the retry policy.
   Subsequent retries include summaries of failed attempts to
   discourage repetition.
9. **Deterministic repair** — a family of model-free repair mechanisms
   (gcc-diagnostic-driven repair — missing `;`, missing `}`,
   stray characters, fix-it suggestions — include repairs, dead-code
   removal, duplicate-definition eradication, prefix dedup,
   side-consistency restore, brace/semicolon consensus, the python literal
   repairs, the symbol rename/deletion repairs derived from API evolution,
   and the majority-side rescue). Each mechanism runs only on its own diagnostic
   trigger, and its result is revalidated before acceptance. For C/C++, the
   compiler's own diagnostics drive the repair category. On merge-attributed
   gate failures, a bounded causal repair loop builds an impact graph, extracts
   related conflict clusters, and tries deterministic repairs —
   diagnostic-suggested substitution, edit-derived rename propagation,
   declaration injection, and evidence-gated transformation families — before
   the model repair task. Evolution relations mined from the participating
   branches feed hypotheses and transformation families; repeatedly successful
   transformations can be generalized and, after verification, promoted into
   reusable deterministic repair rules. This combination of fixed repair rules
   with branch-derived example transformations
   was influenced in part by **BuCoR** (see
   [Research foundations and inspiration](#research-foundations-and-inspiration)).
10. **Typed decision questions (introduced in s30).** Where a task requires
    choosing among alternatives, assessing a hypothesis or classifying
    evidence rather than producing code, the decision model answers a typed
    question through the optional SystemOne endpoint. Decisions inform
    resolution and repair but cannot bypass mandatory checks or authorize
    promotion. One, the conflict-shape classification, overrides the risk policy
    under the conditions described below.

    *Response contract.* Each question has a closed response space: a
    *single choice* among options that Capybase supplies (or "none of the
    above") or a *claim verdict* (supported, contradicted or insufficient
    evidence) on a relationship between two source-anchored symbols. Any
    other response is discarded, so the endpoint cannot introduce code.
    Questions are bounded before they are sent and budgeted per conflict
    unit and per session; the values are listed under
    [Setup](#5-provider-configs-for-live-runs-canonical-endpoint-mechanism).

    *Application criteria.* Responses without scores are not filtered by
    score. Where scores are given, failure attribution, empty-side
    arbitration, candidate ranking and whole-file selection require the
    chosen option to lead its nearest alternative by at least 0.10; a
    smaller lead is a near tie, and the response is not used. For failure
    attribution this requirement applies only to the answer that ends the
    repair attempt. Wholesale-rewrite and add/add decisions instead require
    the chosen option to hold at least 0.60 of the total score. Other
    questions impose no score threshold.

    *Failure behavior.* The decision service has no fallback: without a
    configured endpoint no question is asked. If a question exceeds the
    local bounds or the budget, if the endpoint rejects its kind, if
    the request fails or if the response is invalid, the mechanism
    proceeds without a decision.

    The ten query types fall into three roles: attributing a failure and
    interpreting a conflict, selecting and preserving content, and
    investigating the repository to find the evolved form of a symbol. The last
    three form an iterative investigation: screening proposes a correspondence
    hypothesis, retrieval gathers further evidence when screening is
    inconclusive, and confirmation evaluates the hypothesis
    against the evidence.

    - **Failure attribution.** Following a build-gate failure, the resolver
      determines whether changes to the merged files could remedy the failure.
      A deterministic screen precedes model-assisted attribution: diagnostics
      the gate localizes to a merged path trigger repair directly. A decision
      question is issued only when the diagnostics identify failing files
      and all lie outside the merged paths. The evidence comprises the build
      diagnostics, merged paths, content digests of the merged files and both
      parents, and the screen's verdict. Classification of the failure as
      independent of the merge terminates repair and triggers escalation; other
      responses, near ties and unsuccessful requests permit repair to continue.
    - **Conflict-shape classification.** The classification assigns a region one
      of four shapes: mutual rewrite, disjoint additions, removal against
      modification, or one side unchanged. It draws on bounded digests of the
      three versions and on the measured retention of the shared original. For
      a mutual rewrite, or when one side is unchanged, the resolver accepts
      a candidate whose mandatory checks have passed when the preservation
      heuristics are the only checks whose warnings call for a retry. For any
      other answer, and when the question fails, the warnings keep their effect.
      The resolver recognizes a mutual rewrite without a question when both
      sides keep at most 34% of a shared original of ten or more lines.
    - **Candidate ranking.** Several candidates that passed the mandatory
      checks may still be available when a conflict unit exhausts its attempt
      budget or is about to escalate. The resolver then chooses the best
      resolution among them, judged on each candidate's code alone, in light
      of the region's three versions, the classification above, and each
      candidate's provenance and text. The chosen candidate replaces the
      default, retaining its own validation results; the compile floor and the
      test suite still apply to the composed file. Without a usable answer, that
      default stands.
    - **Empty-side arbitration.** One side of a region may be empty (a
      deletion) while the other kept the region with edits, which leaves a
      choice between honoring the deletion and keeping the edited content.
      The choice rests on which side deleted, how extensively the surviving
      content was modified, whether later work depends on the region's
      content, the replayed commit's stated intent, and a file-level era
      vote. The era vote identifies the side whose distinctive identifiers
      predominate in regions that git merged without conflict, indicating the
      file's API era. The region is resolved to the deletion or the surviving
      content and undergoes normal validation. On "None" (a partial merge is
      needed), a near tie or a failed question, resolution proceeds through the
      remaining mechanisms.
    - **Whole-file choice after a stalled repair.** If a merged file still
      fails its build after the repair loop while both sides' complete files
      build successfully, the resolver decides which side's complete file
      should replace it. It considers what each side's file would keep and
      discard relative to the other, the era vote, the symbols in the file
      that later commits require, and the commit's subject. The chosen file
      is written and checked again at once; on any failure the previous
      content is restored. On "None", a near tie or a failed question, the
      merged file remains unchanged.
    - **Wholesale-rewrite intent.** A deterministic resolution may retain a
      minimally modified version of a file despite a wholesale rewrite on the
      other side. When the era vote favors the side that was kept and no
      model-produced candidate was accepted, the resolver chooses between
      the deterministic resolution and the rewrite's complete file. The decision
      rests on both sides' churn and on the share of their combined
      conflict-region content that the current resolution preserves.
      A "take the rewrite" decision replaces the resolution with the rewrite's
      complete file, which then undergoes the normal validation; otherwise
      the deterministic resolution stands.
    - **Add/add construction.** Both sides may have created the same file
      with no common base; the resolver then decides which side's file to keep.
      The decision rests on bounded digests of both files. The chosen side's
      file replaces the structural resolution, which otherwise stands.
    - **Evolved-form screening.** A repository scan presents the definition,
      declaration and call sites that might be the evolved form of a symbol
      the replayed change uses, each with its line. Selecting a site yields a
      correspondence hypothesis: the entity at that site is the symbol's evolved
      form, possibly under a different name. "None" permanently rejects the
      sites shown and leads to retrieval selection; "insufficient evidence"
      keeps them eligible and prompts further evidence gathering.
    - **Retrieval selection.** When screening yields no site, the decision model
      selects the next deterministic retrieval or terminates the search.
      Available retrievals cover definitions anywhere in the repository,
      near-name definitions, calls within other bodies, remaining call sites
      of the old form, receiver declarations, methods on the same data, member
      declarations and absence verification. Retrieved sites become candidates
      for subsequent screening, with their associated observations contributing
      evidence. Insufficient evidence or an unsuccessful request triggers
      retrieval in a fixed deterministic order. The symbol remains unresolved if
      the investigation exhausts its allotted rounds.
    - **Claim confirmation.** A chosen site is then probed deterministically for
      migrated callers of the evolved form and for remaining sites of the old
      form. When the probes yield additional evidence, the decision model
      assesses whether it supports the correspondence hypothesis: that the
      entity at the site is the symbol's evolved form. A supported verdict lets
      the resolver adopt the correspondence; a contradicted verdict rejects it
      for the current investigation; insufficient evidence leaves
      the hypothesis unconfirmed.
11. **Replay-series recovery** (experimental, off by default) — when a
    step of a commit series escalates, the original branch is snapshotted,
    valid alternative candidates from earlier steps are retained as choice
    points, and a counterfactual probe forks an isolated worktree to replay
    the series with an alternative. The speculative history is adopted
    only if it passes the original escalation point under the normal
    correctness policy and the authoritative ref has not moved
    (a compare-and-swap); otherwise the original branch stands untouched.

### Validation

Validation operates at three levels: the individual candidate, the composed file
and the completed rebase. Mandatory checks reject the candidate or stop the step
on failure; advisory checks report warnings.

Mandatory checks on each candidate:

- **No conflict markers** left in the splice.
- **Exact splice scope** — the splice stays within the conflict region.
- **Non-empty resolution** — unless a deletion mechanism produced it.
- **Balanced braces** — a model-generated resolution must match the net brace
  depth of both sides' versions.
- **Syntax** — the language's parser accepts the resolved region.
- **AST preservation** — structure outside the conflict region survives the splice.

Mandatory checks once the candidate is spliced into the file:

- **Compile floor** — the fully-spliced file is compile-checked after every
  resolution. Python: `py_compile`. Rust: `cargo check` or `rustc`. C/C++: the
  project's own compile command — the file's `compile_commands.json` entry, or
  a whole-tree build (`make`/`cmake`) supplied as `[tests] pre_continue`. A
  C/C++ file with neither is refused, since without a compile command no verdict
  can be given. Single-file compilation provides a preliminary syntax check, not
  verification of compilation in the project context. Causal differential
  validation then compares the candidate's typed diagnostics with those
  of the pristine replay target: build failures reject the candidate only when
  attributed to the merge, and the gate abstains when attribution cannot be
  established. Non-code files (markdown, lockfiles, prose) are exempt from
  structural compile gates but remain subject to conflict-marker
  and content checks.
- **Test suite** (when `[tests] suite` is set) — the project's own suite forms
  the second stage of the gate on each step; the step continues only if the
  suite passes. A merge-attributed build failure triggers repair without running
  the suite. If the failure cannot be attributed to the merge, the suite still
  runs. As with build errors, the repair chains receive test-target compile
  and link errors with their locations. Each failed test is represented
  by a separate root diagnostic containing its output.
  The suite runs once per content.

After a clean rebase, **silent-resurrection detection** (default on)
compares the result against content the target branch deliberately deleted.
Under the default policy (`resurrection_policy = "stop"`) the discovery of
any such content escalates the run; `"warn"` records the finding and continues.

For a warning from the checks below, the risk policy determines whether to
retry, to escalate when retries are exhausted, or to accept with the
warning recorded.

- **Preservation heuristics** — copying one side verbatim, dropping a side's
  additions, and preserving too few of a side's added structural entities.
- **Obligations** — the candidate drops a side's edits, a symbol that later
  commits require, or a dependency of the base.
- **Unattributed code** — the candidate contains code that neither side added.
- **Verifier-model critic** (default on) — an LLM judge assesses whether the
  resolution preserves both sides' semantic intent. It assesses every candidate
  whose provenance is not stamped `deterministic`: candidates from LLM
  resolution and block capture, as well as those assembled without a model by
  combination search. Opt out with `features.llm_critic = false`.

### Semantic assurance

Eligible accepted resolutions can also be checked behaviorally using
probes executed against the original parent, the original replay, the
evolved target, and the candidate. Divergences can produce behavioral
obligations and concrete counterexamples. The check is a shadow pass: it
runs after the gates pass, journals what it finds, and never enforces.
Semantic assurance ran non-enforcing on 752 eligible flows in s29 and 291 in
s30. Enforcement would have rejected two cases in s29 (2/752, 0.27%) and none in
s30 (0/291). Probe support currently covers Python and C/C++. Rust semantic
probing is currently disabled because single-file compilation is too noisy
without crate context. The behavioral framing and targeted-test perspective
behind this layer were influenced in part by **sMerge** (see
[Research foundations and inspiration](#research-foundations-and-inspiration)).

### Adaptive routing and evaluation

Capybase uses an adaptive scheduler rather than a fixed mechanism sequence,
because the mechanisms differ widely in cost and in the states they resolve.
In both published evaluations a conservative rule-based policy had authority
over mechanism ordering. A learned policy also ranked the eligible
mechanisms, without authority. s29 used a frozen policy snapshot; s30 loaded the
policy shipped with the repository, trained on the s29 evaluation, in every
session. Its highest-ranked mechanism matched the scheduler's choice in 566 of
8,829 recorded routing decisions. In s29, selected inexpensive deterministic
alternatives were also evaluated against cloned state in counterfactual trials
that could not affect the candidate; s30 did not enable these trials.

Each mechanism attempt records its outcome, changes in residual and
obligation counts, wall time, and any model or validation calls. These
journals support offline routing analysis, policy training, reporting,
and exact replay (`capybase policy-replay`, `capybase harvest-report` <!-- # readme-guard: allow -->).
Replaying the frozen learned-policy snapshot reproduced all 18,225 rankings
recorded during the s29 evaluation.

### Language support

**Python, Rust, and C/C++** receive first-class support: the full mechanism
portfolio, compile-checked verification, and deterministic repair. A
grammar-free abstract parser (no tree-sitter dependency) resolves the enclosing
AST node (`def`/`fn`/`impl`/`struct`) for entity-level merge context across ~13
languages. For C/C++, lightweight skeleton extractors (`adapters/c_skeleton.py`,
`adapters/cpp_skeleton.py`) recover top-level entity names (includes, macros,
typedefs, structs, function signatures, globals) using a depth-tracking token
scanner rather than a full parser, and supply them as global context in
oversized-file prompts. LSP diagnostics (`rust-analyzer`, `pyright`) are
available as a deeper check via `validation.enable_lsp_diagnostics`.

C/C++ has no single whole-tree build command comparable to `cargo check`,
so each repository supplies a project-specific compile command through
`[tests] pre_continue` (for example `make -j4`, or a tracked script that
configures and builds) or through its `compile_commands.json`. If any C/C++ file
touched by the replayed commits lacks a compile command, `capybase rebase`
refuses the operation before modifying the repository and reports the affected
files and remedy. Whether the command actually compiles the resolved file is the
project's own responsibility.

A failing build counts against the candidate only if causal differential
validation attributes the failure to the merge (see
[Validation](#validation)). When the build system itself fails (missing
autotools macros, a broken toolchain), the build cannot verify the
candidate: the single-file syntax check that still runs is no substitute
for it, and the candidate is held for review.

### Reasoning models

capybase is built for reasoning models (VibeThinker, DeepSeek-R1 style) that
emit long thinking chains. Three settings matter:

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
post-candidate obligation repair, gcc-diagnostic repair) construct their
candidates without a model and run before or instead of further LLM calls.
The RAG experience store self-populates from accepted resolutions. Experience
replay is enabled for normal runs but disabled during evaluation: a store seeded
from earlier runs can replay stale resolutions and compromise baseline
comparability. Self-consistency is available but disabled by default.

Structural resolution, combination search, the replay planner, adaptive routing
and RAG are integral to the default resolver, without activation toggles; their
triggers and gates determine when they run. Still experimental and off by
default: replay-series recovery with speculative branches, the comment-jury
enforcement, and the counterfactual shadow.

**Evaluation posture.** Both published rounds used semantic assurance only
as a non-enforcing check, gave the rule-based scheduler authority over
mechanism ordering and kept the learned routing policy evaluation-only;
the current release keeps these settings
([Semantic assurance](#semantic-assurance),
[Adaptive routing](#adaptive-routing-and-evaluation)). s29 enabled
counterfactual evaluation and s30 did not; s30 enabled the separate decision
endpoint and turned the critic off for conflicts above 120 lines (it remained
on for 33 sessions).

### Results

The s30 evaluation retains the requirement for marker-free resolutions,
strengthens build verification and introduces upstream project test suites
as a behavioral success criterion: the resolved tree must build and pass its
registered suite. Textual similarity to the historical human resolution is no
longer required for PASS; it remains a descriptive measurement. Admission
requires prior demonstration that the historical human resolution satisfies the
same build and test requirements. The criterion is not uniformly stricter: it
can reject textually similar resolutions that fail behavioral validation
and accept textually dissimilar resolutions that satisfy it.

On the 322 retained cases common to both evaluations, recorded PASS outcomes
decreased from 299 to 290, while mean token similarity increased from 0.9837
to 0.9899. The changed evaluation protocols preclude interpreting the PASS
difference as an isolated measure of resolver quality.

#### Evaluation methodology

**How a case is judged.** For each case, the harness reconstructs the repository
from the upstream commit ancestry surrounding the historical merge, using
dependencies appropriate to that era. The patch map may apply a commit's change
mechanically before the resolution session. Model inputs comprise the base, both
sides and structural context; the historical human resolution is not supplied
to the resolver.

The session gate comprises the family's build and registered test suite. At
scoring, the harness runs the build on the resulting tree, reusing successful
session builds for C/C++ when the tree is unchanged. Test-suite results are
reused for previously gated content. Unlike the product's causal differential
validation, evaluation PASS requires a successful build and suite run on
the final tree, irrespective of failure attribution ([Validation](#validation)).
The suite provides both repair feedback and behavioral evaluation evidence and
is therefore not a held-out test set. Content hashes in this section are
computed from resolved conflict files, not entire trees.

**The human-resolution baseline.** The historical human resolution is inserted
into the conflict to construct the *human-resolution baseline* and serves as the
reference for token similarity. A passing baseline establishes that a resolution
builds and passes the suite under the same registered commands and in the same
environment as the candidate. It does not establish that subsequent candidate
failures are attributable to the resolution. This baseline is distinct from the
pre-conflict baseline that the compile gates compare against (see
[Validation](#validation)).

**Interpretation of PASS.** PASS is behavioral evidence, bounded by what the
suite tests. It is not proof of semantic correctness, nor does it imply that
the rebase completed. Whether a completed rebase would have required review is
a separate measurement: the session's acceptance grade (see [Use](#use)).

| | s29 | s30 |
|---|---|---|
| PASS requires | marker-free, the compile gate, token similarity to the human resolution ≥ 0.90 | marker-free, the tree built, the family's registered suite passed |
| Similarity to the human resolution | a verdict criterion | descriptive only |
| Rust gate | brace balance (the evaluation tree had no crate) | the real crate: `cargo check` with vendored dependencies |
| Suite result on the row | recorded on 4 of the 322 common cases | required |

s29 outcomes cannot be rescored under the s30 rule from existing evidence.

**Costs of the corpus revision.** Requiring the project's own suite provides
behavioral evidence unavailable from compilation and textual agreement alone,
but narrows the corpus:

- Python is represented by two cases of one family, and DuckDB by two cases
  of a single merge commit; results for either family are not evidence of
  general effectiveness.
- Selection favors projects with runnable historical suites and cases whose
  human resolutions build and pass those suites on the evaluation machine. The
  revised corpus has not been shown to be harder, easier or more representative
  than its predecessor.
- Coverage is still bounded by era-dependent build environments and by flaky tests.
- In three cases the human-resolution baseline did not pass during the
  evaluation run although the human resolution is not registered as failing.

**Limitations.** The s30 evaluation measures performance on cases
previously exercised during development, rather than an independent
held-out set; s29, by contrast, excluded 179 cases used in earlier
rounds. Registered project suites also exhibit occasional execution
instability: diagnostic reproductions established that identical resolved
content can receive different test outcomes. These investigations did not
alter the recorded evaluation verdicts.

#### s29 → s30: common-subset comparison

Because the corpus changed between rounds (see [Corpus](#corpus)), the principal
comparison is restricted to the **322 retained s30 cases with counterparts in
the s29 evaluation record**. Cases are matched by id. The s30 corpus manifest
verifies current corpus integrity, not the identity of case content across
evaluations: the corpus was re-mined between rounds, and the s29 trial records
contain neither fingerprints nor copies of the earlier case files. The recorded
conflict-region counts agree for 321 of the 322 cases. One further common case
is excluded as ERA_DEAD. The other 106 retained cases have no counterpart in
the s29 record.

| Metric | s29 | s30 | Change |
|---|---:|---:|---:|
| Paired cases | 322 | 322 | — |
| PASS | 299 | 290 | −9 |
| Non-PASS | 23 | 32 | +9 |
| PASS rate | 92.86% | 90.06% | −2.80 pp |
| Mean token similarity to the human resolution | 0.9837 | 0.9899 | +0.0062 |

Similarity is scored against the human resolution recorded in each
round's corpus.

| Transition | Cases |
|---|---:|
| PASS in both rounds | 270 |
| Non-PASS → PASS | 20 |
| PASS → Non-PASS | 29 |
| Non-PASS in both rounds | 3 |
| **Total** | **322** |

**Analysis of outcome transitions.** Of the 319 cases with content hashes in
both rounds, 141 shipped byte-identical conflict files and 178 shipped
different content.

- Of the 29 PASS losses, **12 shipped a byte-identical conflict file in
  both rounds** (10 now TEST_FAILURE, 2 BUILD_FAILURE). These
  transitions cannot be explained by changes to the resolved conflict
  file itself. The other 17 shipped different content (8 TEST_FAILURE,
  6 BUILD_FAILURE, 3 ESCALATE). The individual causes of the PASS
  losses have not been established.
- Of the 20 PASS gains, 19 shipped different content. Their s29 verdicts
  were 12 ESCALATE, 3 GATE_UNAVAILABLE, 3 WORKING, 1 NEAR_MATCH and
  1 ORACLE_DIVERGENT (see [Historical results](#historical-results-s29)).

**Behavioral acceptance of alternative resolutions.** Ten s30 PASSes on the
common subset score below the 0.90 similarity threshold that s29 required,
measured against the current references. Across the full s30 evaluation,
223 of the 379 PASSes shipped a conflict file different from the
human resolution.

| Family | Paired | s29 PASS | s30 PASS | Lost | Gained |
|---|---:|---:|---:|---:|---:|
| php | 107 | 100 | 99 | 7 | 6 |
| SQLite | 65 | 63 | 55 | 10 | 2 |
| libuv | 46 | 42 | 44 | 2 | 4 |
| nlohmann-json | 35 | 34 | 33 | 2 | 1 |
| Redis | 19 | 17 | 13 | 5 | 1 |
| sea-orm | 15 | 12 | 11 | 3 | 2 |
| json-c | 13 | 11 | 13 | 0 | 2 |
| axum | 11 | 10 | 11 | 0 | 1 |
| tokio | 4 | 4 | 4 | 0 | 0 |
| fmt | 3 | 2 | 3 | 0 | 1 |
| clap | 2 | 2 | 2 | 0 | 0 |
| DuckDB | 2 | 2 | 2 | 0 | 0 |

By language: C 233 → 224 of 250 (24 lost, 15 gained); C++ 38 → 38 of 40
(2 and 2); Rust 28 → 28 of 32 (3 and 3). The common subset contains
no Python cases.

**Composition of the subset.** The 322 common cases constitute a subset of the
s29 corpus selected under the s30 admission criteria (see [Corpus](#corpus)).
They are dominated by C and are not established to be representative of
the old corpus.

#### Current results (s30)

**Population accounting.** The evaluation record accounts for all 431 cases
admitted (see [Corpus](#corpus)) from the corpus inventory of 1,231. The 428
*retained rows* are all the admitted cases except the three classified ERA_DEAD.

| Verdict | Cases |
|---|---:|
| PASS | 379 |
| BUILD_FAILURE | 17 |
| TEST_FAILURE | 27 |
| ESCALATE | 5 |
| ERA_DEAD | 3 |
| **Total** | **431** |

| Population | PASS rate |
|---|---:|
| All admitted cases (the recorded result) | 379/431 = 87.94% |
| Without the ERA_DEAD rows | 379/428 = 88.55% |
| Without ERA_DEAD and the three lost evaluations (adjusted) | 379/425 = 89.18% |

The adjusted rate excludes three Redis cases (`INFRA_LOST`) that could not be
evaluated because their test servers collectively exceeded the 7 GB memory
ceiling. They were not re-scored under a higher ceiling. The other two ESCALATEs
ended with validation exhausted.

| Family | Language | Cases | PASS | BUILD_FAILURE | TEST_FAILURE | ESCALATE | ERA_DEAD |
|---|---|---:|---:|---:|---:|---:|---:|
| json-c | C | 14 | 14 | 0 | 0 | 0 | 0 |
| libgit2 | C | 4 | 3 | 1 | 0 | 0 | 0 |
| libuv | C | 49 | 47 | 1 | 1 | 0 | 0 |
| php | C | 162 | 145 | 7 | 10 | 0 | 0 |
| Redis | C | 23 | 14 | 2 | 2 | 3 | 2 |
| SQLite | C | 70 | 58 | 2 | 9 | 0 | 1 |
| DuckDB | C++ | 2 | 2 | 0 | 0 | 0 | 0 |
| fmt | C++ | 5 | 5 | 0 | 0 | 0 | 0 |
| nlohmann-json | C++ | 45 | 41 | 0 | 3 | 1 | 0 |
| Flask | Python | 2 | 2 | 0 | 0 | 0 | 0 |
| axum | Rust | 11 | 11 | 0 | 0 | 0 | 0 |
| clap | Rust | 6 | 6 | 0 | 0 | 0 | 0 |
| sea-orm | Rust | 15 | 11 | 3 | 0 | 1 | 0 |
| serde | Rust | 19 | 16 | 1 | 2 | 0 | 0 |
| tokio | Rust | 4 | 4 | 0 | 0 | 0 | 0 |
| **Total** | | **431** | **379** | **17** | **27** | **5** | **3** |

ERA_DEAD is a run-specific verdict: a baseline that fails in one run may
pass in another.

**Cases not present in s29.** The 106 retained rows without counterparts in the
s29 record form a separate stratum: 89 PASS, 8 BUILD_FAILURE, 7
TEST_FAILURE, 2 ESCALATE.

**Similarity and exact reproduction.** Mean token similarity to the
human resolution over the 428 retained rows is 0.989. Of the 425 retained rows
with a content hash, 158 shipped the human resolution byte for byte (156 PASS, 2
TEST_FAILURE).

#### Mechanism measurements

Mechanisms ran on different populations of resolution states, so their solve
rates are not comparable as estimates of overall effectiveness. LLM resolution,
for example, was eligible in 138 states and attempted in 106. "Solved" means
that the mechanism resolved the state it was invoked on, not that it alone
accounts for the final accepted rebase or that the case passed: PASS
additionally requires the build and the suite to pass on the final tree. The
mechanism names are defined in the resolver documentation,
[docs/deterministic-resolution.md](docs/deterministic-resolution.md).
The measurements in this section and the routing count under
[Adaptive routing](#adaptive-routing-and-evaluation) are derived from
the session journals corresponding to the recorded evaluation results, excluding
three superseded sessions.

Fifteen mechanisms account for 8,792 of the 8,797 attempts journaled in
those sessions:

| mechanism | attempts | solved per attempt | median wall time |
|---|---:|---:|---:|
| LLM | 106 | 97.2% | 29.3 s |
| semantic investigation | 175 | 21.7% | 1.0 s |
| structural resolve | 768 | 44.8% | 58 ms |
| source candidate portfolio | 411 | 73.7% | 42 ms |
| combination search | 947 | 6.2% | 3 ms |
| empty side fragment | 840 | 8.6% | <1 ms |
| block capture | 418 | 1.7% | <1 ms |
| framed union | 427 | 1.2% | <1 ms |
| step-shape reuse | 892 | 3.4% | <1 ms |
| edit-pattern reuse | 862 | 2.6% | <1 ms |
| test-gated side picker | 418 | 0.0% | <1 ms |
| list union | 424 | 0.0% | <1 ms |
| docs union | 424 | 0.0% | <1 ms |
| exact-history reuse | 840 | 0.0% | 1 ms |
| generated file side | 840 | 0.0% | <1 ms |

Only generative requests recorded under mechanism attempts are counted:
candidates, repairs, adjudication ballots and comment reconciliation. LLM
resolution accounted for 124 such requests, block capture for 9 decision
requests, and combination search for 18, all in sessions where the
verifier-model critic was enabled and judged its candidates. No other mechanism
recorded a generative request. These counts are not evaluation-wide totals:
outside mechanism attempts, the record indicates only whether a session made a
generative request, not how many.

**Use of the decision endpoint (s30).** The session journals record each
mechanism's decisions rather than the endpoint's requests, so the counts
below are derived from those events: 378 decision questions in all,
across 106 cases. They are not comparable with the generative requests
above, which cover mechanism attempts only.

| Query type | Questions asked | Outcome in the evaluation |
|---|---:|---|
| Semantic investigation: screening, retrieval selection, claim confirmation | 267 | across 107 investigations; the journals do not split these by query type |
| Empty-side arbitration | 83 | 71 selected the deletion (in 11 of those the resulting composition was then declined), 5 kept the surviving content, 7 discarded as near ties |
| Conflict-shape classification | 18 | in 10 mutual rewrites and 2 conflicts with one side unchanged the resolver accepted the candidate instead of retrying on the preservation heuristics' warnings; 5 removal-against-modification and 1 insufficient-evidence answers changed nothing; 3 further units were classified without a new question, 2 by the retention threshold and 1 from a cached answer |
| Whole-file choice after a stalled repair | 6 | 2 selections, 4 abstentions |
| Add/add construction | 4 | 3 chosen sides fell below the 0.60 share and 1 answer was none of the above; the structural resolution was retained in all 4 |
| Failure attribution | 0 | all 70 failures went to repair without a question: 69 identified merged paths, and one contained no parseable error-file location |
| Candidate ranking | 0 | never two distinct validated candidates available |
| Wholesale-rewrite intent | 0 | preconditions never occurred |

**Deterministic and model contribution (s30).**

**Model participation.** Generative endpoint usage is recorded for 425 of the
428 retained rows: 285 involved at least one generative request and 140 involved
none. The remaining three rows are evaluations lost to infrastructure.
Generative requests for conflict resolution and comment reconciliation were
recorded in 281 and 25 sessions, respectively, with overlap between the
categories. Of the 379 PASS cases, 142 had no recorded generative requests for
conflict resolution and 138 had none for any task. Of the 140 sessions without
a recorded generative request, 8 recorded a decision question; the remaining 132
recorded no inference request to either endpoint.

**Code provenance.** The final candidate descended from model-generated
code in 74 cases, 60 of them PASS; on the 322 common cases, in 25 under
s29 and 56 under s30.

**Decision provenance.** Whether model-assisted assessments influenced
the selection, repair or validation of a resolution is not recorded per
candidate: the journals hold only the decisions each mechanism reports (the
table above). Even a candidate assembled entirely from source-derived content
may have been selected through a model-assisted decision or accepted after such
a decision set aside a preservation heuristic's warning.

**Acceptance and PASS are distinct.** The acceptance grade (see
[Use](#use)) was recorded beside the verdict. On the 379 PASS rows it was
AUTO_APPLY for 57, PROPOSE_FOR_REVIEW for 189 and STOP for 88; 45 rows
carry no recorded grade. The latter two grades, which cover 277 PASS rows,
would require explicit approval if a candidate were retained for promotion
or publication. Two PASS outcomes come from sessions that had escalated:
their scratch was deleted, and the harness's own build and suite passed
the content they left.

#### Evaluation configuration and provenance

**Models.** All s29 numbers were produced with **Google Gemma 4 E4B**,
served by llama-server on local hardware. The s30 evaluation used the
same model (Gemma 4 E4B QAT Q4_K_XL) through a local provider
configuration with its calibration profile, and added a second endpoint
for typed decisions (SystemOne on llama-server) backed by a separate
decision model, d3-flash 9B Q4_K_M.

**Protocol.** Both rounds used a single-run protocol: one recorded result
per case, with no majority reruns. A recorded result may encompass multiple
model retries, build retries and suite runs within a session. For a case re-run
after an infrastructure interruption, the record retains the final attempt. The
s30 configuration was fixed before launch: temperature 0.2, a single sample, and
self-consistency disabled. No experience retrieval occurred, since each case ran
in a fresh worktree with an empty experience store.

**Run integrity (s30).**

| Property | Value |
|---|---|
| Evaluation commit | `7bd59d358` |
| Run | 2026-12-21 to 2026-12-24 |
| Admitted cases accounted for | 431 of 431 |
| Corpus manifest | `v2@9b565e8d68c6` |
| Verdict rule | `resolved+built+registered-suite-passed/2026-11-25` |

Every row carries the corpus manifest stamp, its case fingerprint, the trial
id and the verdict rule.

**Reproducibility.** The paired analysis includes an s30 row only if its
manifest stamp and case fingerprint match the corresponding manifest values.
Mismatched rows are identified and excluded. The launch, preflight, manifest and
analysis commands are documented in the runbook
([docs/HARVEST-RUNBOOK.md](docs/HARVEST-RUNBOOK.md)). <!-- # readme-guard: allow -->
Per-case extracts of the earlier rounds and of the s30 evaluation are
under `docs/results/`; the s30 verdict tables, PASS rates, mean
similarity, and acceptance and model-involvement counts above can be
recomputed from `docs/results/s30/`. Only aggregate s29 results are published in
the repository; without the per-case record, the s29 side of the comparison
cannot be recomputed from the published data.

#### Verdicts and metrics

**s30** (`resolved+built+registered-suite-passed`). **PASS** = the
conflict was resolved (marker-free), the tree built under the family's
build gate, and the suite registered for the family passed on the
shipped tree. **BUILD_FAILURE** / **TEST_FAILURE** = the
human-resolution baseline passed in this run, and the build / the
registered suite failed on the resolution's tree. **ESCALATE** = no
resolution was verified: the resolver stopped (validation exhausted) or
the evaluation was lost to infrastructure (`INFRA_LOST`). **ERA_DEAD** =
the gate could not run, or the human-resolution baseline did not pass
under the same build and suite; it is never a PASS. **UNVERIFIED** = the
human-resolution baseline passed and this resolution's suite could not
decide, or no suite is registered for the family. Token similarity to
the human resolution is reported on every row and is not a verdict criterion.

#### Historical results (s29)

s29 ran 1,268 cases on commit `5ea57f7` under its own verdict rule
(PASS: marker-free, the compile gate, token similarity to the human
resolution ≥ 0.90): 1,149 PASS among the 1,261 real-conflict cases
(91.1%), with the model involved at some stage in 788 of the 1,268 runs.
Its other verdicts for runs that did not stop were WORKING (built, with
similarity below 0.90 and both sides' changes preserved), NEAR_MATCH
(similarity between 0.80 and 0.90) and ORACLE_DIVERGENT (a marker or brace
failure, or similarity below 0.80). ESCALATE meant that the resolver stopped
for a human; GATE_UNAVAILABLE, that the gate rejected the human resolution
as well and so could not judge the case. In the comparison above every
non-PASS verdict is counted alike.

## Test suites

Three tiers, separated by dependency and execution model: pytest excludes tests
requiring fetched data, and the corpus suite excludes tests making model calls.
Deterministic-only coverage belongs in unit or corpus tests; live-eval is
reserved for end-to-end runs that exercise the model and full orchestrator. The
upstream projects' registered suites run within live-eval, both in the session
gate after the build and on the human-resolution baseline.

| | pytest (unit) | corpus-tests | live-eval |
|---|---|---|---|
| **What it runs** | unit tests for every mechanism: parsers, verifiers, repair mechanisms, orchestrator flows (mocked gates) | the historical human merge (the reference) through the real verification floors: `py_compile`, `gcc -fsyntax-only`, `cargo check` in a per-case git worktree | the full orchestrator on real conflicts — actual model calls, full pipeline, the family's registered build and test suite as the gate; optional repeated non-PASS evaluation for noise analysis |
| **Data** | self-contained fixtures; nothing external fetched | real downloaded repos, processed and extracted (fetch script below) | the same real repos |
| **Model calls** | never | never (deterministic) | yes — through the provider config + calibration profile |
| **Entry point** | `pytest tests/ -q` | `./corpus/run.sh [python\|rust\|all]` | `scripts/launch_trial.sh <provider>` (or `scripts/live_eval_realworld.py --provider NAME`) |
| **Wall time** | about 11 minutes serially on the development machine (11.8k tests) | minutes (own runner — never pytest) | hours to days |
| **Purpose** | the per-change regression gate | validates the verifiers + the reference resolutions against real-world conflict shapes | end-to-end evaluation used for published README results |

After clone and build (`.venv` created per Setup above):

```bash
# 1. unit — always runnable, no prerequisites.  Add -n <workers> to run
#    in parallel where memory allows.
.venv/bin/python -m pytest tests/ -q

# 2. corpus — one-time fetch (~325MB+ archives; licenses require
#    attribution, not redistribution — everything fetched is gitignored)
.venv/bin/python scripts/fetch_mergeconflict_datasets.py --language python --limit 50
./corpus/run.sh python        # or rust, or all

# 3. live-eval — requires a provider + calibration profile (Setup steps
#    3 and 5); a run without one is an error, by design.  Each trial runs
#    in a directory of its own and reads nothing from earlier trials;
#    --resume continues a trial with the selection recorded at its launch.
#    Families without a registered suite are left out; naming a case from
#    one is refused.
scripts/launch_trial.sh my-provider
#    Or the harness directly.  An optional stability mode for development
#    runs adds --repeat-nonpass 3.
.venv/bin/python scripts/live_eval_realworld.py --provider my-provider \
    --out /tmp/results.json --preserve-flights /tmp/flights
```

### Corpus

The corpus consists of **non-git-resolvable conflicts**: cases in which git's
three-way merge leaves conflict markers. Cases are mined from upstream
histories; each carries both sides, the merge base, and the actual human
resolution as the reference. Only families with a registered build and test
suite take part in the evaluation.

| Family | Language | Cases on disk | Registered suite | In the s30 evaluation |
|---|---|---:|---|---:|
| axum | Rust | 11 | yes | 11 |
| clap | Rust | 6 | yes | 6 |
| DuckDB | C++ | 501 | yes | 2 |
| Flask | Python | 2 | yes | 2 |
| fmt | C++ | 5 | yes | 5 |
| json-c | C | 14 | yes | 14 |
| libgit2 | C | 4 | yes | 4 |
| libuv | C | 49 | yes | 49 |
| nlohmann-json | C++ | 45 | yes | 45 |
| php | C | 162 | yes | 162 |
| Redis | C | 23 | yes | 23 |
| sea-orm | Rust | 15 | yes | 15 |
| serde | Rust | 19 | yes | 19 |
| SQLite | C | 70 | yes | 70 |
| tokio | Rust | 4 | yes | 4 |
| ClickHouse | C++ | 81 | no | — |
| Cython | Python | 220 | no | — |
| **Total** | | **1,231** | | **431** |

**Admission criteria.** Family admission requires registered build and test
commands; case admission requires the human resolution, inserted into the
conflict, to build and pass the registered suite on the evaluation machine.
DuckDB cases are admitted individually under the same measurement. Of the 1,231
cases in the inventory, 301 (ClickHouse and Cython) lack a registered suite, and
only two of the 501 DuckDB cases are admitted, leaving 431 cases. The admission
policy excludes suites requiring more than 5 GB of memory; each evaluation case
ran under a 7 GB ceiling covering all its processes.
[`corpus/UNBUILDABLE.md`](corpus/UNBUILDABLE.md) records each case that fails
these admission checks, with the failure's classification and the measurement
that supports it.

**How the corpus changed since s29.** The s29 corpus held 1,502 cases in 23
families; the inventory now holds 1,231 in 17. Families were re-mined and
enlarged, and libgit2 was added. Families and individual cases were removed when
no revision of their source tree could build and run the registered suite on the
evaluation machine, or when the human resolution did not pass that suite;
SQLite, for example, went from 133 cases to 70.

Corpus coverage does not necessarily reflect language support: Python is
first-class (see [Language support](#language-support)), but Flask is its only
family with a registered suite in the current corpus.

Everything fetched or mined is gitignored and regenerated by scripts;
nothing derived from the upstream repositories is tracked. The corpus
manifest records each case's id and content fingerprint, and the manifest
check refuses a corpus that has drifted from it rather than silently
skipping a case.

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
