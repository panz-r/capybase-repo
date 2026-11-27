# AGENTS.md — operating instructions for the capybase agent

## Model endpoints & provider configs

Live LLM endpoints (the eval harnesses `scripts/live_eval*.py`,
`scripts/run-live-test.sh`, anything making real model calls) are resolved
**exclusively through provider configs** — named JSONs under
`~/.config/capybase/providers/` that carry host+model for the LLM (and
optionally a separate embeddings host+model) plus the REQUIRED calibration
profile. Full reference: `docs/PROVIDER_CONFIG.md`.

- **Never probe ad-hoc URLs to decide an endpoint is "down."** A sprint-18
  session blocked live validation on exactly that false diagnosis (it probed
  a stale repo-toml URL while the real server was serving). The repo's
  `capybase.toml` is a template with NO endpoint. To check connectivity:
  `capybase provider list`, then `capybase provider show <name>` (a full
  resolution check, no guessing).
- **Never put a host, IP, or machine name in any tracked file.**
  `hooks/pre-commit` blocks non-loopback IPv4 literals, `*.local` hostnames,
  and machine-name patterns from staged additions. If an exception is truly
  intentional, mark the line `# endpoint-guard: allow` (greppable).
- **A live run without a calibration profile is an error — by design.** Do
  not add fallbacks, default endpoints, or auto-create profiles; they are
  expensive and never substituted. Profiles are host-free and may be reused
  across hosts/models (explicit selection ⇒ `apply_profile(force=True)`).
- Resolution precedence per field: CLI flag → `CAPYBASE_*` env → provider
  file. Invoke evals as `--provider <name>` (or `CB_PROVIDER` for
  run-live-test.sh).

## Git workflow

### Never push. That is the user's job.

**Do not run `git push`, `git fetch` from a remote, or any remote-mutating
command.** Pushing to the remote is exclusively the user's responsibility.

The agent may:
- Commit directly to the current working branch.
- Create or switch local branches when the user asks.
- Merge local branches (e.g. fast-forward `main` to include a feature branch).

The agent must NOT:
- Push to any remote (`git push`)
- Force-push (`git push --force`, `git push -f`)
- Delete remote branches or tags
- Create or merge pull requests via `gh` or any API

If a task requires publishing work, leave it committed locally and ask the user
to push.

### Branch hygiene

- Work directly on the integration branch (e.g. `dev`); do not create a
  feature branch unless the user asks for one.
- Commit logical units with clear messages.
- Never rewrite history that has been pushed (but since the agent never pushes,
  this is naturally enforced).
- **No text from the corpus repos may enter this repo** as tracked or
  committed content. The corpora are gitignored and stay that way: never add
  them, never paste their text into a source file, test, doc or message.
  Naming a corpus repo, its files, symbols or case ids is fine; a span of
  its content is not. Pin a real case with synthetic code of the same shape.
- Do not use git worktrees. They cost disk space.

### Commit messages

Format is enforced by `hooks/commit-msg`: `<type>: ` from the closed set,
subject ≤72 characters, no trailing period, body required for
fix/feat/refactor/perf. The hook checks format only; the content rules
below are yours to keep.

- **Describe the actual problem a commit fixes.** Say what was wrong in
  the code's own terms; never cite a label a public-repo reader cannot
  resolve from the committed tree (issue numbers, review findings, trial
  ids — any local-ledger label, whatever its lettering). Tracked files,
  commits and corpus case ids resolve; when in doubt, name the
  mechanism, file, or behavior.
- Say what changed, why, and what was checked. State the verification as
  it was: passed, failed, not run, or not applicable.
- One causally coherent change per commit. Bundling unrelated edits
  because one session produced them is not a unit.
- Describe only what the commit contains. Never present planned or
  unverified work as done.
- Record any limitation the commit leaves open.
- No test-count tallies. Keep lines under 96 characters.

Types are defined by the primary effect of the committed change, not the
activity that prompted it:

- `fix` — corrects behavior wrong in the committed tree. A broken test's
  correction is `fix` if repo behavior dominates the delta, `test` if only
  the test's own defects are repaired.
- `feat` — new mechanism or capability.
- `test` — primary delta is suite content: added, refined, or
  restructured.
- `docs` — prose only.
- `refactor` — structure or clarification with no behavior or coverage
  change; if it also fixes a defect it is `fix`, with the restructuring
  noted in the body.
- `perf` — performance with no behavior change.
- `chore` — repo maintenance touching no product or test behavior; not an
  escape hatch.
- `revert` — manually written reversions; Git's own `Revert "…"` form is
  accepted as-is.
- `review` — reserved: adds or revises review artifacts. A code change
  prompted by review is `fix`/`feat`.

Avoid mega-subjects (the subject is a summary; the body is the
narrative), bullet-only bodies with no mechanism story, and subjects that
name files instead of reasons.

## Scratch hygiene (/tmp is RAM — do not use it)

`/tmp` on this box is a **tmpfs**: every byte is RAM (2026-11-19, the user's
law after an OOM kill took a live trial and a mining run — 16G of other-tool
tmpfs + concurrent cpp builds + deep git walks crossed the line on 59G).
All scratch goes under `/var/tmp` (disk-backed):

- Run scripts set `TMPDIR=/var/tmp/...` (Python's `tempfile` defaults to
  `/tmp` otherwise) and `CAPYBASE_WORKTREE_DIR=/var/tmp/...` for the live
  harness's per-case repos.
- Heavy git walks (scenario mining, blob:none lazy-fetch re-mine) and heavy
  builds (cpp cmake) **serialize** — never concurrently.
- **Builds and test suites run serial, under a memory limit** (2026-11-25,
  the user's law: a php-src suite run eight tests wide, with PHP's memory
  limit off, grew one test process to 9.6 GB, and the OOM kill took the
  user's session): one build job, one test worker, inside
  `systemd-run --user --scope -p MemoryMax=7G -p MemorySwapMax=0 ...`,
  sized no higher than what is free at launch.
- **A case that needs more than about 7 GB to build is not a candidate for
  the corpus.**
- **A case whose suite needs more than 5 GB is non-runnable** (2026-11-27,
  the user's decision: such a case may be important, but it is not
  practical for a corpus that must run many times over a development
  cycle). It leaves the corpus and is registered in `corpus/UNBUILDABLE.md`
  with the measured reason. A scope is stopped at that line, below its
  cap: the cap alone lets the kernel's OOM killer fire inside the scope
  (four times on 2026-11-27), which the user sees as an OOM kill.
- Clean your own scratch (`/var/tmp` target caches, probe dirs) when a task
  finishes — don't leave it for the next run.
- `du -sh /var/tmp/* | sort -rh | head` finds the consumers fast; week-old
  session scratch is fair game to remove (its work is committed).

## The corpus standard

(2026-11-27, the user's direction, after the per-merge verification.) A
smaller, higher-quality corpus that actually runs as intended, with its
test cases actually extracted and usable, is worth much more than a larger
one. This is the standard for every future extension of the corpus: a case
enters only with build and test commands that were verified on its own
tree, and a case that cannot pass on this machine leaves
(`corpus/UNBUILDABLE.md`).

## Deterministic mechanisms

A mechanism **derives candidates** for a resolution. It sits within a flow
that validates; it has no validators of its own. The derivation must be
sound. The candidate may be wrong.

- **Sound derivation**: the step that produces a candidate is justified by
  its inputs alone. If producing it would require a fact the inputs do not
  contain, the mechanism cannot produce it.
- **A candidate is material the flow judges.** The mechanism does not
  decide whether it is right, and must not decide on the flow's behalf.
- **Leave validation to the flow.** A mechanism that vets its own candidate
  and acts on the verdict has taken the flow's role. Add no validator for
  one mechanism's candidates.
- **A rule about the text is not a finding about the change.** That two
  texts are disjoint, overlapping, or one contained in the other says what
  the lines are, not what either side meant. Do not derive intent from the
  shape of the text.
- **A recorded case is a test, not a proof.** Never tune a rule to the
  recorded cases.
- **No oracle**, and nothing derived from it, in any input.
- **Verdict-affecting changes are the user's to commission.
