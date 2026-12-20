"""Provider config: the canonical host+model identity for live runs.

A *provider config* is a small JSON file, stored OUTSIDE any repository
(default ``~/.config/capybase/providers/<name>.json``), that names:

- the completion (LLM) endpoint: ``base_url`` + ``model`` (+ optional key),
- optionally a SEPARATE embeddings endpoint: ``base_url`` + ``model``
  (embeddings may live on a different host than the LLM),
- the calibration profile to run with (``model_profile[.<name>].json``).

Design contract (the anti-hardcoded-endpoint rules):

- Calibration profiles carry NO host information. A profile is the tuned
  knob set for a model family and may be REUSED against a different host or
  model — endpoint identity belongs to the provider config, capability
  calibration belongs to the profile.
- Live runners (the eval harnesses, run-live-test.sh) resolve their endpoint
  ONLY through :func:`resolve_provider`. Resolution precedence per field:
  explicit CLI flag → environment variable → provider file value.
- Running without a calibration profile is an ERROR, not a fallback.
  Profiles are expensive to create; nothing here ever auto-creates one or
  silently substitutes defaults when one is missing.
- No host, IP, or machine name is baked into this package. When nothing is
  configured the resolver raises :class:`ProviderError` with instructions
  instead of guessing an endpoint.

File format (``providers/<name>.json``)::

    {
      "name": "nova-gemma4",              # optional; defaults to file stem
      "profile": "e2b",                   # REQUIRED — model_profile[.e2b].json
      "llm": {                            # REQUIRED
        "base_url": "http://host:8086/v1",
        "model": "chat",
        "api_key": "sk-local",            # optional literal (local servers)
        "api_key_env": "MY_KEY"           # or: read the key from this env var
      },
      "embeddings": {                     # OPTIONAL — omit when the endpoint
        "base_url": "http://other:8085/v1",   # has no /v1/embeddings
        "model": "embed"
      },
      "systemone": {                      # OPTIONAL (M15-1) — the Decisions
        "base_url": "http://host:8080/v1",    # endpoint at <base>/systemone;
        "model": "decision",                  # absent = capability OFF
        "api_key": "sk-local",                # (never an error, no fallback)
        "api_key_env": "MY_KEY"
      }
    }

Flat top-level aliases (``base_url``, ``model``, ``api_key``, ``profile``,
``embeddings_base_url``, ``embeddings_model``) are accepted for hand-written
single-endpoint files.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping

from capybase.calibration_profile import ModelProfile, apply_profile
from capybase.config import Config, default_config_dir

PROVIDER_SUBDIR = "providers"

# Environment variables. The CAPYBASE_BASE_URL / CAPYBASE_MODEL /
# CAPYBASE_API_KEY trio predates provider configs and stays supported as
# per-field OVERRIDES (explicit user intent), never as silent defaults.
ENV_PROVIDER = "CAPYBASE_PROVIDER"
ENV_BASE_URL = "CAPYBASE_BASE_URL"
ENV_MODEL = "CAPYBASE_MODEL"
ENV_API_KEY = "CAPYBASE_API_KEY"
ENV_PROFILE = "CAPYBASE_PROFILE"

#: RR43-07 (RF-890): THE shared shell-export vocabulary — every env
#: name ``capybase provider show --shell`` can emit. cli.py's emitter
#: validates each emitted name against this tuple, and the live
#: harness's unknown-env gate consumes it: the gate's old
#: quoted-literal scan REFUSED the interpolated export forms
#: (``f"export CAPYBASE_PROFILE_PATH=..."``) and the DOCUMENTED
#: shell-resolution flow (AGENTS.md: ``eval "$(capybase provider show X
#: --shell)"``) bricked every live run at the misspelling gate for the
#: repo's OWN exported names.
SHELL_EXPORT_ENV_NAMES = (
    ENV_BASE_URL, ENV_MODEL, ENV_PROFILE, ENV_API_KEY,
    "CAPYBASE_EMBEDDINGS_BASE_URL", "CAPYBASE_EMBEDDINGS_MODEL",
    "CAPYBASE_SYSTEMONE_BASE_URL", "CAPYBASE_SYSTEMONE_MODEL",
    "CAPYBASE_SYSTEMONE_API_KEY",
)

# Placeholder key for OpenAI-compatible local servers that ignore auth.
# Not a secret; only used when nothing more specific is configured.
DEFAULT_API_KEY = "sk-local"


class ProviderError(RuntimeError):
    """Raised when a live run cannot resolve a complete provider config.

    The message always carries the fix (which file/flag/env to set) — a run
    must never continue on guessed endpoint defaults.
    """


def providers_dir(config_dir: str | Path | None = None) -> Path:
    """Directory holding provider JSONs (``<config_dir>/providers``)."""
    base = Path(config_dir).expanduser() if config_dir else default_config_dir()
    return base / PROVIDER_SUBDIR


def profile_path_for(name: str, config_dir: str | Path | None = None) -> Path:
    """Map a profile name to its file: ``e2b`` → ``model_profile.e2b.json``,
    ``default`` (or ``""``) → ``model_profile.json``. A value containing a
    path separator or ending in ``.json`` is used as-is (explicit path)."""
    if not name or name == "default":
        return providers_dir(config_dir).parent / "model_profile.json"
    if os.sep in name or name.endswith(".json"):
        return Path(name).expanduser()
    return providers_dir(config_dir).parent / f"model_profile.{name}.json"


@dataclass
class ProviderConfig:
    """The merged, effective provider identity (host + model + profile ref)."""

    name: str = ""
    profile: str = ""  # profile NAME (or explicit path) — required non-empty
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    api_key_env: str = ""
    embeddings_base_url: str = ""
    embeddings_model: str = ""
    # The Decisions endpoint (M15-1/S30-196): OPTIONAL by the embeddings
    # rule — absent means the capability is OFF, never an error, never a
    # fallback. Precedence per field: CLI → CAPYBASE_SYSTEMONE_* env → file.
    systemone_base_url: str = ""
    systemone_model: str = ""
    systemone_api_key: str = ""
    systemone_api_key_env: str = ""
    # Where each piece came from, for the run log ("cli", "env", "file:<path>",
    # "default"). Diagnostics only — never consulted by logic.
    provenance: dict[str, str] = field(default_factory=dict)

    def describe(self) -> str:
        """One-line summary for run logs: endpoint, model, profile, sources."""
        src = self.provenance.get("base_url", "?")
        prof = self.provenance.get("profile", "?")
        bits = [f"endpoint: {self.base_url} model={self.model}"]
        bits.append(f"profile={self.profile or '-'} [llm:{src}, profile:{prof}]")
        if self.embeddings_base_url:
            bits.append(
                f"embeddings={self.embeddings_model}@{self.embeddings_base_url}"
            )
        if self.systemone_base_url:
            # RR51-05: the decisions seats are WIRED and live (the
            # M15-2+ landing; R88's sessions consume them) — the operator
            # string says so now.
            bits.append(
                f"decisions={self.systemone_model}@{self.systemone_base_url} "
                "(decisions: wired)"
            )
        return " ".join(bits)

    def problems(self) -> list[str]:
        probs: list[str] = []
        if not self.base_url:
            probs.append("llm.base_url is empty")
        if not self.model:
            probs.append("llm.model is empty")
        if not self.profile:
            probs.append(
                "profile is empty — a calibration profile is REQUIRED "
                "(create one with `capybase calibrate`; profiles are never "
                "auto-created)"
            )
        return probs


@dataclass
class ResolvedProvider:
    """A validated ProviderConfig plus its loaded calibration profile."""

    provider: ProviderConfig
    profile: ModelProfile | None = None
    profile_path: Path | None = None  # where the profile was loaded from

    @property
    def config(self) -> ProviderConfig:
        return self.provider


def load_provider_file(path: str | Path) -> ProviderConfig:
    """Load and minimally validate one provider JSON file."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise ProviderError(
            f"provider config not found: {p}. Pass a name resolved under "
            f"{providers_dir()} or an explicit file path."
        )
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except OSError as exc:
        # RR37-47 (RR18-54): name the path — a permission-denied or
        # swept config presented as a raw traceback where the CLI's
        # ProviderError handling promises a clear refusal
        raise ProviderError(
            f"provider config {p} could not be read: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise ProviderError(f"provider config {p} is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ProviderError(f"provider config {p} must be a JSON object")

    # Absence is a capability's documented off state; a present section
    # that is not an object is none. Read as absent, a hand-corrupted
    # file silently switched a capability off — the shape the profile
    # loader refuses, at the three sections of this file it did not
    # reach. A present corrupt section fails the load.
    for section in ("llm", "embeddings", "systemone"):
        value = data.get(section)
        if value is not None and not isinstance(value, dict):
            raise ProviderError(
                f"provider config {p}: section {section!r} must be a JSON "
                f"object, not {type(value).__name__}")
    llm = data.get("llm") or {}
    emb = data.get("embeddings") or {}
    so = data.get("systemone") or {}
    if not llm and (data.get("base_url") or data.get("model")):
        # Flat single-endpoint file: hoist the top-level aliases into llm.
        llm = {
            k: data[k]
            for k in ("base_url", "model", "api_key", "api_key_env")
            if data.get(k)
        }

    cfg = ProviderConfig(
        name=str(data.get("name") or p.stem),
        profile=str(data.get("profile") or ""),
        base_url=str(llm.get("base_url") or data.get("base_url") or ""),
        model=str(llm.get("model") or data.get("model") or ""),
        # RR38-92: the flat alias the docstring promises — its three
        # siblings carry it; without it a mixed-form file (nested llm +
        # flat api_key) dropped the literal key and every live run
        # authenticated as the documented default until a 401 named it
        api_key=str(llm.get("api_key") or data.get("api_key") or ""),
        api_key_env=str(llm.get("api_key_env") or data.get("api_key_env") or ""),
        embeddings_base_url=str(
            emb.get("base_url") or data.get("embeddings_base_url") or ""
        ),
        embeddings_model=str(
            emb.get("model") or data.get("embeddings_model") or ""
        ),
        systemone_base_url=str(so.get("base_url") or ""),
        systemone_model=str(so.get("model") or ""),
        systemone_api_key=str(so.get("api_key") or ""),
        systemone_api_key_env=str(so.get("api_key_env") or ""),
        provenance={k: f"file:{p}" for k in ("base_url", "model", "profile",
                                             "embeddings_base_url", "embeddings_model",
                                             "systemone_base_url", "systemone_model")},
    )
    return cfg


def resolve_provider(
    *,
    provider: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    profile: str | None = None,
    embeddings_base_url: str | None = None,
    embeddings_model: str | None = None,
    systemone_base_url: str | None = None,
    systemone_model: str | None = None,
    systemone_api_key: str | None = None,
    environ: Mapping[str, str] | None = None,
    config_dir: str | Path | None = None,
) -> ResolvedProvider:
    """Resolve the effective provider config for a live run.

    Precedence per field: CLI argument → environment variable → provider
    file. The provider file itself is selected by the ``provider`` argument
    (a name under ``<config_dir>/providers/`` or an explicit ``.json`` path)
    or ``CAPYBASE_PROVIDER``.

    Raises :class:`ProviderError` — with concrete fix instructions — when no
    endpoint source exists at all, when the required fields are missing after
    merging, or when the referenced calibration profile cannot be loaded.
    Never guesses, never falls back, never auto-creates.
    """
    env = os.environ if environ is None else environ

    # --- select the provider file (name under providers/, or explicit path)
    provider_spec = provider or env.get(ENV_PROVIDER, "").strip() or None
    cfg = ProviderConfig()
    if provider_spec:
        candidate = Path(provider_spec).expanduser()
        if candidate.suffix == ".json" or candidate.parent != Path("."):
            path: Path = candidate
        else:
            path = providers_dir(config_dir) / f"{provider_spec}.json"
        cfg = load_provider_file(path)
        cfg.provenance["provider"] = f"file:{path}"

    def _pick(key: str, cli_val: str | None, env_var: str, current: str) -> str:
        """Merge one field: CLI → env → current (file) value; track source."""
        if cli_val:
            cfg.provenance[key] = "cli"
            return cli_val
        env_val = env.get(env_var, "").strip()
        if env_val:
            cfg.provenance[key] = "env"
            return env_val
        return current

    cfg.base_url = _pick("base_url", base_url, ENV_BASE_URL, cfg.base_url)
    cfg.model = _pick("model", model, ENV_MODEL, cfg.model)
    cfg.profile = _pick("profile", profile, ENV_PROFILE, cfg.profile)
    cfg.embeddings_base_url = _pick(
        "embeddings_base_url", embeddings_base_url, "CAPYBASE_EMBEDDINGS_BASE_URL",
        cfg.embeddings_base_url,
    )
    cfg.embeddings_model = _pick(
        "embeddings_model", embeddings_model, "CAPYBASE_EMBEDDINGS_MODEL",
        cfg.embeddings_model,
    )
    if bool(cfg.embeddings_base_url) != bool(cfg.embeddings_model):
        raise ProviderError(
            f"incomplete embeddings config{' ' + cfg.name if cfg.name else ''}: "
            "the embeddings section needs BOTH base_url and model (or neither "
            "— absent means embeddings follow the main endpoint, which is fine)."
        )
    # Decisions endpoint: same per-field precedence; OPTIONAL — an absent
    # section leaves all fields empty and that is a VALID configuration
    # (capability off). A half-configured section (base_url without model
    # or vice versa) IS a problem: half a pointer can never be used.
    cfg.systemone_base_url = _pick(
        "systemone_base_url", systemone_base_url,
        "CAPYBASE_SYSTEMONE_BASE_URL", cfg.systemone_base_url,
    )
    cfg.systemone_model = _pick(
        "systemone_model", systemone_model,
        "CAPYBASE_SYSTEMONE_MODEL", cfg.systemone_model,
    )
    cfg.systemone_api_key = _pick(
        "systemone_api_key", systemone_api_key,
        "CAPYBASE_SYSTEMONE_API_KEY", cfg.systemone_api_key,
    )
    if not cfg.systemone_api_key and cfg.systemone_api_key_env:
        cfg.systemone_api_key = env.get(cfg.systemone_api_key_env, "").strip()
        cfg.provenance["systemone_api_key"] = f"env:{cfg.systemone_api_key_env}"
    if bool(cfg.systemone_base_url) != bool(cfg.systemone_model):
        raise ProviderError(
            f"incomplete decisions config{' ' + cfg.name if cfg.name else ''}: "
            "the systemone section needs BOTH base_url and model (or neither "
            "— absent means the capability is off, which is fine)."
        )
    cfg.api_key = _pick("api_key", api_key, ENV_API_KEY, cfg.api_key)
    if not cfg.api_key and cfg.api_key_env:
        cfg.api_key = env.get(cfg.api_key_env, "").strip()
        cfg.provenance["api_key"] = f"env:{cfg.api_key_env}"
    if not cfg.api_key:
        # Local llama-servers ignore auth; this placeholder is the documented
        # convention, not a secret. Provider files should set a real key when
        # the endpoint checks one.
        cfg.api_key = DEFAULT_API_KEY
        cfg.provenance["api_key"] = "default"

    # --- hard refusals (the no-fallback contract) -------------------------
    if provider_spec is None and cfg.base_url == "" and cfg.model == "":
        raise ProviderError(
            "no model endpoint configured. Refusing to guess one. Fix by "
            "either:\n"
            "  1. --provider NAME        (a JSON under "
            f"{providers_dir(config_dir)}/; see `capybase provider list`)\n"
            "  2. CAPYBASE_PROVIDER=NAME (same lookup via environment)\n"
            "  3. CAPYBASE_BASE_URL=URL CAPYBASE_MODEL=ID (per-field "
            "environment override)\n"
            "Provider files live OUTSIDE the repository; hosts and IPs are "
            "never tracked in repo code (a pre-commit hook enforces this)."
        )
    problems = cfg.problems()
    if problems:
        raise ProviderError(
            f"incomplete provider config{' ' + cfg.name if cfg.name else ''}: "
            + "; ".join(problems)
        )

    # --- load the calibration profile (required, never auto-created) ------
    prof_path = profile_path_for(cfg.profile, config_dir)
    try:
        prof = ModelProfile.load(prof_path)
    except ValueError as exc:
        raise ProviderError(
            f"calibration profile {cfg.profile!r} at {prof_path} is "
            f"INVALID: {exc}. Fix the profile (or re-run "
            "`capybase calibrate`) — invalid settings are never silently "
            "ignored.") from exc
    if prof is None:
        raise ProviderError(
            f"calibration profile {cfg.profile!r} could not be loaded from "
            f"{prof_path}. Profiles are never auto-created or substituted — "
            "run `capybase calibrate` to produce one, or fix the 'profile' "
            "field in the provider config."
        )
    cfg.provenance.setdefault("profile", "cli-or-env")
    return ResolvedProvider(
        provider=cfg, profile=prof, profile_path=prof_path
    )


def calibration_applied_payload(report: dict, *,
                                provider: "str | None" = None) -> dict:
    """RF-719 (RR35-24): the ONE payload spelling for the
    ``calibration_applied`` audit fact. apply_to_config's own law:
    "live runs must still record WHICH calibration was in force" —
    but the fact landed at ONE entry point (the main CLI
    orchestrator) while the candidate flow and the dry-run
    rehearsal construct their OWN orchestrators whose session
    journals — the artifacts a harvest or human reads — recorded
    nothing. Every entry point journals the same shape from this
    builder: an audit fact that depends on which door you entered by
    is not an audit fact."""
    return {
        "provider": provider,
        "model": report.get("profile_model"),
        "path": str(report.get("profile_path")),
        "sections": list(report.get("sections") or []),
        "prompt_layout": report.get("prompt_layout"),
    }


def apply_to_config(
    cfg: Config, resolved: ResolvedProvider, *, force_profile: bool = True
) -> tuple[Config, list[str], dict]:
    """Apply a resolved provider onto a Config.

    Sets the completion endpoint (``model.base_url/model/api_key``) and, when
    the provider names one, the embeddings endpoint
    (``memory.embeddings_base_url/embeddings_model``). The calibration
    profile's knobs are applied with ``force_profile=True`` semantics: an
    EXPLICITLY selected profile is intentional reuse and applies even when
    its recorded model name differs from the endpoint's model id (the
    orchestrator's implicit name-match gate only governs ambient profiles).

    Returns ``(config, overridden_knob_names, application_report)`` — the
    report names the profile (path + model), which sections applied, and
    the calibrated prompt layout, so entry points can journal the audit
    trail (the old model_profile_applied event died with the ambient
    path; live runs must still record WHICH calibration was in force).
    """
    p = resolved.provider
    cfg.model.base_url = p.base_url
    cfg.model.model = p.model
    cfg.model.api_key = p.api_key
    # Provenance for `capybase config explain`: the provider's own provenance
    # map already distinguishes file / env / cli wins.
    _prov_src = lambda key: (
        f"provider '{p.name}' ({p.provenance.get(key, '?')})")
    cfg.record_source("model.base_url", _prov_src("base_url"))
    cfg.record_source("model.model", _prov_src("model"))
    cfg.record_source("model.api_key", _prov_src("api_key"))
    if p.embeddings_base_url or p.embeddings_model:
        if p.embeddings_base_url:
            cfg.memory.embeddings_base_url = p.embeddings_base_url
            cfg.record_source("memory.embeddings_base_url",
                              _prov_src("embeddings_base_url"))
        if p.embeddings_model:
            cfg.memory.embeddings_model = p.embeddings_model
            cfg.record_source("memory.embeddings_model",
                              _prov_src("embeddings_model"))
    # Decisions endpoint (M15-1): present → copy through; absent → the
    # SystemOneConfig default (empty = capability off). Never a fallback.
    if p.systemone_base_url or p.systemone_model:
        cfg.systemone.base_url = p.systemone_base_url
        cfg.systemone.model = p.systemone_model
        cfg.systemone.api_key = p.systemone_api_key
        cfg.systemone.api_key_env = p.systemone_api_key_env
        cfg.record_source("systemone.base_url", _prov_src("systemone_base_url"))
        cfg.record_source("systemone.model", _prov_src("systemone_model"))
        # RR21-23: the credentials ride the same provenance as the
        # endpoint they authenticate — the model api_key sibling
        # (line 396) records its source; the systemone pair used to
        # copy silently, and `config explain` reported the audit's
        # most security-relevant values as unrecorded defaults.
        cfg.record_source("systemone.api_key",
                          _prov_src("systemone_api_key"))
        cfg.record_source("systemone.api_key_env",
                          _prov_src("systemone_api_key_env"))
    # apply_profile returns a NEW ModelConfig (model_copy); assign it back.
    cfg.model, overridden = apply_profile(
        cfg.model, resolved.profile, force=force_profile
    )
    _profile_src = (
        f"calibration profile ({getattr(resolved.profile, 'model', '?')} "
        f"@ {getattr(resolved, 'profile_path', '?')})")
    for _knob in overridden:
        cfg.record_source(f"model.{_knob}", _profile_src)
    # The provider-named profile is the COMPLETE calibration: its prompt
    # section becomes the process-wide active PromptProfile (the eval/live
    # prompt layout follows the calibration; no repo-local ambient path).
    # Explicit env overrides still win (the calibrate A/B axes): the
    # environment's own list of axes decides whether an arm is set, so this
    # seat cannot lag the reader.
    from capybase.prompt_profile import env_prompt_arm_active, set_active_profile
    if not env_prompt_arm_active():
        # STRICT: an invalid prompt section raises (surfaced by callers as
        # a fatal ProviderError with the concrete axis/value message).
        set_active_profile(resolved.profile.prompt.profile)
    # Safety section: calibrated retry budgets + escalation thresholds onto
    # PolicyConfig (per-model policy, not config-only).
    # Capability flags + embeddings calibration (enable_embedding_rag flips
    # config.memory.retriever; embedding_min_similarity/calibration/fusion
    # from calibrate-embeddings ride onto MemoryConfig). Previously applied
    # by the orchestrator's ambient overlay — now the provider path's job.
    # What the two optional sections below applied is what the audit
    # report names at the end: a default section applies nothing, and a
    # section's name in the report says a value of the config is its doing.
    _prof = resolved.profile
    _embeddings_applied = False
    if getattr(_prof, "enable_embedding_rag", False):
        # graduated (zero-flags purge): rag is unguarded.
        if cfg.memory.retriever == "lexical":
            cfg.memory.retriever = "embedding"
            cfg.record_source("memory.retriever", _profile_src)
            _embeddings_applied = True
    # The three writes below each record their source, as the retriever
    # above and the policy keys below do: an overwritten memory value
    # that `config explain` reports as the config's own is the audit the
    # record exists for.
    _emb_sim = getattr(_prof, "embedding_min_similarity", None)
    if _emb_sim is not None:
        cfg.memory.embedding_min_similarity = float(_emb_sim)
        cfg.record_source("memory.embedding_min_similarity", _profile_src)
        _embeddings_applied = True
    _emb_cal = getattr(_prof, "embedding_calibration", None)
    if _emb_cal:
        cfg.memory.embedding_calibration = dict(_emb_cal)
        cfg.record_source("memory.embedding_calibration", _profile_src)
        _embeddings_applied = True
    _fusion = getattr(_prof, "fusion_method", None)
    if _fusion:
        cfg.memory.fusion_method = str(_fusion)
        cfg.record_source("memory.fusion_method", _profile_src)
        _embeddings_applied = True
    _safety = getattr(resolved.profile, "safety", None)
    _safety_applied = _safety is not None and not _safety.is_default
    if _safety_applied:
        cfg.policy.max_retries_per_unit = _safety.max_retries_per_unit
        cfg.policy.max_critic_retries_per_unit = (
            _safety.max_critic_retries_per_unit)
        cfg.policy.max_recovery_retries_per_unit = (
            _safety.max_recovery_retries_per_unit)
        cfg.policy.critic_confidence_escalate_threshold = (
            _safety.critic_confidence_escalate_threshold)
        cfg.record_source("policy.max_retries_per_unit", _profile_src)
        cfg.record_source("policy.max_critic_retries_per_unit", _profile_src)
        cfg.record_source("policy.max_recovery_retries_per_unit", _profile_src)
        cfg.record_source(
            "policy.critic_confidence_escalate_threshold", _profile_src)
        overridden = list(overridden) + [
            "safety.max_retries_per_unit",
            "safety.max_critic_retries_per_unit",
            "safety.max_recovery_retries_per_unit",
            "safety.critic_confidence_escalate_threshold",
        ]
    # Audit-2 U1: the prompt profile's retry_schedule axis was calibration-
    # DOE-only (nothing read it at runtime). The provider path is the complete
    # calibration, so the axis maps onto policy.max_retries_per_unit here —
    # AFTER the safety section (a NON-default retry_schedule is the newer
    # prompt-calibration signal; STANDARD leaves whatever policy carries).
    from capybase.prompt_profile import RetrySchedule
    _rs = resolved.profile.prompt.profile.retry_schedule
    if _rs is not RetrySchedule.STANDARD:
        cfg.policy.max_retries_per_unit = {
            RetrySchedule.LIGHT: 1,
            RetrySchedule.AGGRESSIVE: 3,
        }[_rs]
        # RR23-11: the overwrite must carry its OWN provenance — the
        # safety section (or no one) recorded this key a moment
        # earlier, and a value from prompt.retry_schedule wearing the
        # safety section's source (or the config default's silence)
        # is exactly the misleading audit `config explain` exists to
        # prevent: the profile says 2, the schedule enforces 1, and
        # explain would blame the safety section for the 1.
        cfg.record_source(
            "policy.max_retries_per_unit",
            f"prompt.retry_schedule ({_rs.value}) @ {_profile_src}")
        overridden = list(overridden) + ["prompt.retry_schedule"]
    report = {
        "profile_path": str(getattr(resolved, "profile_path", "") or ""),
        "profile_model": getattr(resolved.profile, "model", ""),
        "prompt_layout": resolved.profile.prompt.profile.output_layout.value,
        "sections": (
            ["capability", "quality", "prompt"]
            + (["safety"] if _safety_applied else [])
            + (["embeddings"] if _embeddings_applied else [])),
        "overridden_knobs": list(overridden),
    }
    return cfg, overridden, report
