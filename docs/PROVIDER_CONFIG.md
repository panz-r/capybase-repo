# Provider configs — the canonical endpoint mechanism

**One rule: no host, IP, or machine name lives in this repository.** Live
runs resolve their model endpoint exclusively through a *provider config* —
a small JSON outside the repo — together with the calibration profile it
references.

This page is the reference; `src/capybase/provider_config.py` is the
implementation (its docstring carries the full schema), README §5 is the
quickstart.

## Why this exists

Sprint 18's live validation was blocked for a session on "the model endpoint
is down." It wasn't. Endpoint identity then lived in three inconsistent
places — the repo `capybase.toml` (a stale `localhost` tunnel URL), the
user-level config (a different host and port), and a LAN IP hardcoded in an
eval script — and a health probe against the wrong one produced a confident
false diagnosis. Provider configs replace all three with a single named
artifact, and a pre-commit hook keeps endpoint identifiers from re-entering
tracked files.

## The provider config

Stored under `~/.config/capybase/providers/<name>.json` (the shared capybase
config dir — outside every repo). Referenced by name (`--provider acme`) or
by explicit path (`--provider /path/to/acme.json`).

```json
{
  "name": "acme",                    // optional; defaults to the file stem
  "profile": "e2b",                  // REQUIRED — model_profile[.e2b].json
  "llm": {                           // REQUIRED
    "base_url": "http://your-server:8086/v1",
    "model": "chat",
    "api_key": "sk-local",           // optional literal (local servers)
    "api_key_env": "MY_KEY"          // or: read the key from this env var
  },
  "embeddings": {                    // OPTIONAL — the embeddings endpoint
    "base_url": "http://other-host:8085/v1",   // may be a DIFFERENT host
    "model": "embed"
  },
  "systemone": {                     // OPTIONAL (M15) — the Decisions
    "base_url": "http://decision-host:8080/v1",  // endpoint (SystemOne):
    "model": "decision",              // structured questions at <base>/systemone
    "api_key": "sk-local",           // absent = capability OFF (not an error)
    "api_key_env": "MY_KEY",
    "caps": {                        // optional MEASURED caps block (see
      "questions_per_request": 1,     // scripts/systemone_probe.py — paste
      "latency_ms_p50": null          // what the probe measured)
    }
  }
}
```

Flat top-level aliases (`base_url`, `model`, `profile`,
`embeddings_base_url`, `embeddings_model`) are accepted for hand-written
single-endpoint files.

### The Decisions endpoint (`systemone`)

The Decisions capability (M15) lets capybase ask cheap bounded
**choice** questions — a hundred decision queries cost less than one
generative prompt — while the generative model keeps every task that
produces or edits code. The endpoint speaks a small JSON contract:
a request carries `{model, version, kind, question, options, context,
none_option}`; the answer carries `{choice, probabilities?,
confidence?}` verbatim. Answers are membership-validated (an answer
naming an unoffered option is a fault, not an answer) and the client is
**fail-open**: any transport fault, malformed answer, or locally-refused
question returns a no-answer outcome — a run with decisions behaves
exactly like a run where every decision failed.

Readiness semantics: **absent = off, never a fallback.** A provider
without a `systemone` section is perfectly valid; a half-configured one
(`base_url` without `model` or vice versa) is refused. The question seats are
WIRED and live (RR51-11: the M15-2+ landing; production `ask_question`
sites consume them); configured is live, never idle.

Measure an endpoint's caps (latency by packet size, NONE semantics,
version handling — a handful of decision calls, never generative):

```bash
python scripts/systemone_probe.py --provider <name>
```

## Resolution rules

Precedence **per field**: CLI flag → environment variable → provider file.
The `capybase` CLI itself defines only the two selection flags
(`--provider`, `--profile`, plus the global `--config`); the per-field
endpoint flags in the middle column live in the **eval harnesses**
(`scripts/live_eval.py`, `scripts/live_eval_realworld.py`) — they are not
`capybase` subcommand flags.

| Field | CLI | Environment |
|---|---|---|
| provider selection | `--provider NAME_OR_PATH` (`capybase`) | `CAPYBASE_PROVIDER` |
| calibration profile | `--profile` (`capybase`) | `CAPYBASE_PROFILE` |
| LLM base URL | `--base-url` (harness only) | `CAPYBASE_BASE_URL` |
| LLM model id | `--model` (harness only) | `CAPYBASE_MODEL` |
| API key | `--api-key` (harness only) | `CAPYBASE_API_KEY` |
| embeddings URL / model | `--embeddings-base-url` / `--embeddings-model` (harness only) | `CAPYBASE_EMBEDDINGS_BASE_URL` / `CAPYBASE_EMBEDDINGS_MODEL` |
| decisions URL / model / key | `--systemone-base-url` / `--systemone-model` / `--systemone-api-key` (harness only) | `CAPYBASE_SYSTEMONE_BASE_URL` / `CAPYBASE_SYSTEMONE_MODEL` / `CAPYBASE_SYSTEMONE_API_KEY` |

Hard refusals — `ProviderError` with fix instructions, never a guess:

- nothing configured at all (no provider, no explicit flags/env);
- a required field missing after merging (`llm.base_url`, `llm.model`);
- **no calibration profile** — profiles are expensive to create; nothing
  auto-creates, substitutes, or falls back to uncalibrated defaults.

## Calibration profiles are host-free

A profile (`~/.config/capybase/model_profile[.<name>].json`, written by
`capybase calibrate`) records capability/quality knobs for a model family —
`max_tokens`, `json_mode`, `context_window`, generation timeout, sampling
mechanisms. It carries **no host information** and may be reused against a
different host or model: the provider config's `profile` field is an
explicit selection, and an explicit selection applies even when the
profile's recorded model name differs from the endpoint's model id
(`apply_profile(force=True)` — a visible warning, never a silent redirect).
RR47-43 (RF-939, the reference-doc currency law): the ambient profile
loader is RETIRED — a documented no-op shim (`model_profiles.py`:
"never loads a profile, never applies one, never warns"). The provider
config's `profile` field is the ONLY calibration source: wire it
EXPLICITLY (a run without it hard-refuses with ProviderError — the
AGENTS.md law: profiles are never substituted or auto-created).

Knob layering in the eval harnesses: the profile's knobs apply first; the
harness's own corpus-tuned values (per-conflict `max_tokens` sizing, context
window, timeouts) override the ones it knows better empirically; the
`CAPYBASE_CONTEXT_WINDOW`-style env vars remain the final per-run overrides.

## Usage

```bash
capybase provider list                 # what's configured
capybase provider show acme            # full resolution (fails if broken)
capybase provider show acme --shell    # CAPYBASE_* export lines for scripts

# live evals — endpoint comes from the provider, never a flag default:
.venv/bin/python scripts/live_eval_realworld.py --provider acme --case ...
.venv/bin/python scripts/live_eval.py --provider acme
CB_PROVIDER=acme ./scripts/run-live-test.sh
```

`run-live-test.sh` consumes `capybase provider show --shell` output and
writes the resolved endpoint + `model_profile_path` into the run's generated
config, so the rerun logs are self-describing.

## The guard

`hooks/pre-commit` blocks staged additions of non-loopback IPv4 literals,
`*.local` mDNS hostnames, and Windows-style machine names. Enable once per
clone:

```bash
git config core.hooksPath hooks
```

Intentional exceptions (the guard's own test fixtures) mark the line with
the greppable opt-out `# endpoint-guard: allow`.

## Operational notes

- The eval harness's log line keeps the `endpoint: <url> model=<id>` prefix
  (grep-compatible with prior runs) and adds the provider/profile sources.
- Creating a provider config is cheap (one JSON); creating a calibration
  profile is expensive (`capybase calibrate` probes the live endpoint). New
  model on an existing host = new profile, new provider entry pointing at
  it. Same model moved to a new host = new provider entry, same profile.
