# The Python comment-jury enforcement canary envelope

This document is the machine-readable canary spec that used to live as a
`[jury]` section in `capybase.toml`. It was moved here because **nothing
read it**: the section parsed and silently vanished (pydantic ignores
unknown keys), so it documented a contract no code enforced. The
authoritative runtime knobs are the `future.jury_*` fields in
`capybase.toml`; this page records the envelope those knobs operate
within. Nothing safety-relevant is implicit.

## Mode + scope

RR47-50 (RF-940, the envelope-enforceability law): the enforcing
gate (`future.jury_eligible_languages`, config.py) is LANGUAGE-ONLY —
the config's own comment says it "knows the file's language but not
its dataset origin". A dataset restriction is therefore UNENFORCEABLE
by construction: `jury_mode="enforce"` covers EVERY python case in
the corpus (five datasets, including scikit-learn/cython — 206 cases
never shadow-validated). The honest envelope is the enforceable
dimension:

- canary_mode: `enforce` (the mode the canary runs in when enabled)
- canary_language: `python` — the ONLY scoping the runtime gate can
  express
- shadow-validated datasets: `flask-history`, `requests-history`,
  `zenodo-hdiff` — the classes the canary was VALIDATED on. Enforce
  runs OUTSIDE this triple at the operator's risk: pre-shadow the
  additional datasets or add a dataset gate to the config before
  broadening (the loader's case-id → dataset mapping exists; the
  gate's dataset-blindness is a recorded limitation, not a promise).

## Repository allowlist controls

Empty allowlist = apply to every repo in the canary's execution
environment; populated = opt-in per repo. (`repository_allowlist = []`)

## Required deterministic gates

The jury runs ONLY after these; it may never override any of them. These
are always-on; listed for explicitness:

- `py_compile`
- `ast_preserved`
- `splice_scope`
- (RR47-53: `whole_file_syntax` / `executable_token_equality` are
  descriptive names — the checks exist in code under other
  identifiers; the two unresolved names are recorded, not invented
  into the config)

## Jury requirements (conditions for a valid enforcement decision)

- `both_jurors_produced_verdicts`
- `evidence_references_resolve`
- `evidence_packet_complete_and_consistent`
- `executable_fingerprint_matches_frozen`
- `context_truncation_accounted_for`
- `session_candidate_ledger_hashes_bound`

## The four first-class routes + their failure behavior

- `accept` — only when no blocking finding + all evidence
- `comment_counterexample` — bounded comment CEGIS re-loop
- `human_review` — stop + preserve review bundle (safe terminal)
- `code_reopen` — gated (see below)

## Loop budgets

RR47-53 + RR48-05 (reconciled to the LIVE knobs): the comment
reconciliation loop is `policy.comment_reconciliation_retries = 1`
(the value jury_pipeline passes). The old spec's loop budgets DO
exist under other names — RR47-53's "resolved to no knob anywhere"
was an overclaim in the other direction (the defect originates in the
round-47 finding itself): `future.jury_comment_cegis_budget = 2`
(config.py, the `jury_comment_cegis_budget` field — RR51-11 re-pointed by name) carries the spec's EXACT value and bounds the
comment-counterexample re-loop route (jury_pipeline:992);
`policy.max_comment_to_code_repair_retries = 1` (config.py, the `max_comment_to_code_repair_retries` field) is
the live code↔comment repair budget (the old name's direction
inverted, value matching).

## Comment invariants (never relaxed by the jury)

- executable token stream unchanged after the comment pass
- unverifiable inherited claims preserved, not rewritten or deleted
- machine-legal generated doctest comments preserved verbatim
- the jury never directly edits source code

## Code-reopen feature state

Autonomous `code_reopen` stays DISABLED for the Python canary (no
positive-path evidence in the shadow corpus). When a reopen quorum IS met
but the gate is disabled, route to `human_review` — never accept, never
silent suppression.

## Flight recorder

Every enforced decision is reconstructable without re-running the model:
`jury_verdict` + `jury_enforce_decision` artifacts. RR47-53: the old
flag names (`persist_decision_records`, `persist_verdicts`) exist
nowhere — persistence is UNCONDITIONAL in jury_pipeline (no knob).

## Kill switch

One action returns the system to shadow (no merge effect):
set `jury_mode = "shadow"`.

## Automatic STOP conditions

Enforce STOPS on any of these (safety); non-safety drift alerts instead
of shutting down. These are encoded for monitoring/operations, not
enforced in-process:

- any false or unsupported code reopen
- any accepted candidate with an executable-fingerprint mismatch
- any acceptance caused by missing, malformed, stale, or incomplete evidence
- any confirmed incorrect comment change that the recorded jury evidence
  should have blocked
- missing decision artifacts for an enforced route
- divergence from golden replay without an approved configuration change

Alert-only (non-safety) conditions:

- increased latency
- moderate increase in human-review rate
