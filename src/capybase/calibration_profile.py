"""Model profile: calibrated runtime settings for a specific model.

Distinct from :mod:`capybase.calibration`, which fits a *risk* classifier over
validator features. This module stores the model-capability profile produced by
``capybase calibrate``: the runtime knobs (``max_tokens``, ``json_mode``,
``capture_token_entropy``, ``generation_timeout_seconds``) that depend on which
model is behind the OpenAI-compatible endpoint.

Design contract (``Profile wins``):

- A stored profile **overrides** the corresponding ``ModelConfig`` knobs at
  runtime — but ONLY when its ``model`` name matches the active config's model.
- A name mismatch means the profile was fit for a different model and is
  ignored: the user is expected to ``capybase calibrate`` for the new one.
- The overlay is reversible: deleting the profile file restores pure-TOML
  behavior. Missing or corrupt profiles are a no-op (never crash resolution).
- The overlay touches only the tuned knobs; every other ``ModelConfig`` field
  keeps its TOML/default value.

Persistence mirrors :class:`capybase.calibration.CalibrationModel`: a flat JSON
blob under ``.rebase-agent/memory/`` with graceful-absence loading.
"""

from __future__ import annotations

import json
import math
import warnings
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from capybase.config import FUSION_METHODS, ModelConfig
from capybase.prompt_profile import DEFAULT_PROFILE, PromptProfile


def _int_value(section: str, key: str, value: Any) -> int:
    """RR25-07: bool is an int subclass — int(True) is 1, so a
    JSON ``true`` became a 1-second generation timeout (or a
    one-sample quality section) without a whisper. The boolean
    is refused by name."""
    if isinstance(value, bool):
        raise ValueError(
            f"{section}.{key} must be an integer, got bool")
    return int(value)


def _bool_value(section: str, key: str, value: Any) -> bool:
    """RR37-48 (RR25-07's law, the boolean half): bool() coerces any
    truthy — a hand-edited `"json_mode": "false"` loaded as True with
    problems() empty, silently inverting the exact knobs the strict
    loader exists to pin."""
    if not isinstance(value, bool):
        raise ValueError(
            f"{section}.{key} must be a boolean, got "
            f"{type(value).__name__}")
    return value


def _float_value(section: str, key: str, value: Any) -> float:
    """RR25-07: refuse booleans and non-finite floats at intake
    — ``"nan"`` parses to a NaN that every ``<``/``>=`` range
    comparison silently passes (NaN comparisons are all False)."""
    if isinstance(value, bool):
        raise ValueError(
            f"{section}.{key} must be a number, got bool")
    v = float(value)
    if not math.isfinite(v):
        raise ValueError(
            f"{section}.{key} must be finite, got {value!r}")
    return v


@dataclass
class CapabilityProfile:
    """Endpoint-capability settings: what the server supports / how it behaves.

    Probed directly by ``capybase calibrate`` (max_tokens binary-search, json_mode
    / logprobs / context-window detection, latency timing). These overlay
    ``ModelConfig`` via ``apply_profile``. ``problems()`` validates the
    load-bearing knobs; an invalid capability section invalidates only THIS
    section (a bad max_tokens shouldn't discard a good retrieval calibration).
    """

    max_tokens: int
    json_mode: bool
    capture_token_entropy: bool
    generation_timeout_seconds: int
    context_window: int = 0
    avg_latency_ms: float = 0.0
    # Whether the endpoint supports /v1/embeddings. A capability flag probed by
    # calibrate, but it gates RETRIEVAL behavior (the orchestrator switches to
    # the embedding retriever when set). Lives here because it's probed, not
    # calibrated; the retrieval section consumes it.
    enable_embedding_rag: bool = False

    def problems(self) -> list[str]:
        probs: list[str] = []
        if self.max_tokens <= 0:
            probs.append(f"max_tokens={self.max_tokens} (must be > 0)")
        if self.generation_timeout_seconds <= 0:
            probs.append(
                f"generation_timeout_seconds={self.generation_timeout_seconds} "
                f"(must be > 0)"
            )
        if self.context_window < 0:
            probs.append(f"context_window={self.context_window} (must be >= 0)")
        # RR25-07: NaN escapes every < comparison — a NaN latency
        # sailed past this check undetected
        if not math.isfinite(self.avg_latency_ms) or self.avg_latency_ms < 0:
            probs.append(f"avg_latency_ms={self.avg_latency_ms} (must be >= 0)")
        return probs


@dataclass
class QualityProfile:
    """Resolution-mechanism choices: empirically A/B-selected by calibrate.

    ``samples`` / ``two_pass`` / ``plan_search`` / ``prompt_variants`` /
    ``diverse_sampling`` / ``enable_self_consistency``. These overlay
    ``ModelConfig``. Defaults = current built-in behavior (samples=1, all
    mechanisms off), so a profile that omits them is fully backward-compatible.
    """

    samples: int = 1
    two_pass: bool = False
    plan_search: bool = False
    prompt_variants: bool = False
    diverse_sampling: bool = False
    enable_self_consistency: bool = False

    def problems(self) -> list[str]:
        if self.samples < 1:
            return [f"samples={self.samples} (must be >= 1)"]
        return []


@dataclass
class RetrievalProfile:
    """Retrieval (RAG) calibration: written by ``capybase calibrate-embeddings``.

    These do NOT overlay ``ModelConfig``; the orchestrator threads them into
    ``config.memory.*``. Independent from capability/quality so re-tuning the
    embedding floor never disturbs the LLM mechanism settings, and vice versa.

    ``embedding_min_similarity`` is None until a calibration states one. A
    profile that omits the floor overrides nothing: the config keeps its
    own value, where before the profile's default was written over it.
    """

    embedding_min_similarity: float | None = None
    embedding_calibration: dict[str, Any] = field(default_factory=dict)
    fusion_method: str = ""

    def problems(self) -> list[str]:
        # RR25-07: the floor IS load-bearing (it gates every
        # cosine comparison the retriever makes). NaN escapes all
        # range comparisons; values outside [0, 1] are corrupt.
        # RR55-18: 0.0 is flagged TOO — the old "the calibrator
        # writes 0.0 for weak models" rationale is DEAD (RR35-20's
        # degenerate-overlap refusal keeps the DEFAULT instead; no
        # producer path writes 0.0 anymore), so the measured-floor
        # domain is (0.0, 1.0] and the most permissive value in the
        # domain is corrupt until some producer re-earns it.
        # None is no floor stated, and is not a problem.
        out: list[str] = []
        if self.embedding_min_similarity is not None and (
                not math.isfinite(self.embedding_min_similarity)
                or self.embedding_min_similarity <= 0.0
                or self.embedding_min_similarity > 1.0):
            out.append(
                f"embedding_min_similarity={self.embedding_min_similarity} "
                f"(must be a finite value in (0, 1] — the measured-floor "
                f"domain; 0.0 admits every non-negative cosine)")
        # memory.fusion_method's OTHER writer: the config validator
        # refuses an unknown choice at the TOML door, but this value
        # rides from_dict and apply_to_config assigns it onto the live
        # config where no validator runs — an unknown choice would rank
        # every hybrid retrieval by rrf, silently. Same tuple as the
        # config door (FUSION_METHODS). The empty string is the absent
        # marker (no method stated) and is not refused.
        if self.fusion_method and self.fusion_method not in FUSION_METHODS:
            out.append(
                f"fusion_method={self.fusion_method!r} (must be one of "
                f"{', '.join(repr(m) for m in FUSION_METHODS)})")
        return out


@dataclass
class PromptProfileSection:
    """Prompt-rendering calibration: written by ``capybase calibrate``.

    Wraps a :class:`~capybase.prompt_profile.PromptProfile` (output layout,
    history framing, instruction position, outline mode, example cap). Does NOT
    overlay ``ModelConfig`` knobs — the orchestrator applies it via
    :func:`~capybase.prompt_profile.set_active_profile` at init (a process
    global, not a config field). Independent from capability/quality/retrieval
    so re-running ``calibrate`` never disturbs the embedding floor, etc.

    RR34-28 (doc-truth): the STRICT contract — ``PromptProfile.from_dict``
    RAISES on unknown axes, and a missing/invalid prompt section fails the
    whole ``ModelProfile.from_dict`` load (fatal-at-load, not
    degrade-to-default; the old docstring asserted the opposite failure
    mode). ``problems()`` staying empty guards the remaining axes — the
    prompt section's correctness is enforced by the loader itself.
    """

    profile: PromptProfile = field(default_factory=lambda: DEFAULT_PROFILE)

    def problems(self) -> list[str]:
        return []  # prompt rendering has no load-bearing knobs that break resolution


@dataclass
class SafetyProfile:
    """Safety / escalation policy calibration (feedback §2.1).

    Carries the retry budgets and escalation thresholds so they're profile-
    calibrated (per-model) rather than config-only. The orchestrator overlays
    these onto ``PolicyConfig`` when the model name matches, before constructing
    the ``RiskEngine``. Defaults match the built-in ``PolicyConfig`` values so a
    profile that omits the section is fully backward-compatible.
    """

    max_retries_per_unit: int = 2
    max_critic_retries_per_unit: int = 0   # 0 = mirror max_retries (RiskEngine convention)
    max_recovery_retries_per_unit: int = 2
    critic_confidence_escalate_threshold: float = 0.8

    def problems(self) -> list[str]:
        # RR25-07: no longer advisory-by-decree — the orchestrator's
        # _apply_safety overlays these fields DIRECTLY onto
        # PolicyConfig (no default-fallback anywhere on that path),
        # so a negative retry budget or a NaN threshold reached the
        # RiskEngine unvalidated. The section's CONSTRUCT still
        # degrades gracefully on unparseable values (from_dict's
        # except); semantically-bad values invalidate here.
        out: list[str] = []
        if self.max_retries_per_unit < 0:
            out.append(
                f"max_retries_per_unit={self.max_retries_per_unit} "
                f"(must be >= 0)")
        if self.max_critic_retries_per_unit < 0:
            out.append(
                f"max_critic_retries_per_unit="
                f"{self.max_critic_retries_per_unit} (must be >= 0)")
        if self.max_recovery_retries_per_unit < 0:
            out.append(
                f"max_recovery_retries_per_unit="
                f"{self.max_recovery_retries_per_unit} (must be >= 0)")
        if (not math.isfinite(self.critic_confidence_escalate_threshold)
                or self.critic_confidence_escalate_threshold < 0.0
                or self.critic_confidence_escalate_threshold > 1.0):
            out.append(
                "critic_confidence_escalate_threshold="
                f"{self.critic_confidence_escalate_threshold} "
                f"(must be a finite value in [0, 1])")
        return out

    @property
    def is_default(self) -> bool:
        """True when every field matches the default (no override to apply)."""
        # One spelling: compare against a fresh instance instead of
        # repeating the field defaults as literals (a changed default
        # used to leave this answering False for an omitted section,
        # and apply_to_config then wrote the defaults over the
        # operator's TOML policy).
        return self == SafetyProfile()


class ModelProfile:
    """Calibrated runtime settings for one model — a composite of five sections (RR51-08: safety joined).

    ``capability`` (endpoint probing), ``quality`` (mechanism A/B selection),
    ``retrieval`` (RAG calibration), and ``prompt`` (prompt-rendering A/B
    selection) are logically independent: each is produced by a different
    command (``calibrate`` vs ``calibrate-embeddings``), validated separately,
    and may be invalidated without discarding the others. The five are persisted
    together in one file (backward-compatible with the legacy flat format) but
    each section carries its own ``model``-match gate and validation, so
    ``calibrate-embeddings`` rewrites only the retrieval section and never
    disturbs the capability/quality/prompt knobs it didn't re-probe.


    Construction accepts EITHER the section form (``capability=...,
    quality=..., retrieval=..., prompt=...``) OR the legacy flat-kwarg form
    (``max_tokens=..., samples=..., embedding_min_similarity=...``) so existing
    probe/CLI call sites keep working unchanged. ``from_dict`` is the canonical
    loader; direct construction is for the calibrate commands.
    """

    def __init__(
        self,
        model: str = "",
        *,
        capability: CapabilityProfile | None = None,
        quality: QualityProfile | None = None,
        retrieval: RetrievalProfile | None = None,
        prompt: PromptProfileSection | None = None,
        safety: SafetyProfile | None = None,
        probed_at: str = "",
        capybase_version: str = "",
        notes: list[str] | None = None,
        # Legacy flat-kwarg form (accepted for source-compat with probe/CLI sites):
        max_tokens: int = 0,
        json_mode: bool = True,
        capture_token_entropy: bool = False,
        generation_timeout_seconds: int = 60,
        context_window: int = 0,
        avg_latency_ms: float = 0.0,
        enable_embedding_rag: bool = False,
        samples: int = 1,
        two_pass: bool = False,
        plan_search: bool = False,
        prompt_variants: bool = False,
        diverse_sampling: bool = False,
        enable_self_consistency: bool = False,
        embedding_min_similarity: float | None = None,
        embedding_calibration: dict[str, Any] | None = None,
        fusion_method: str = "",
    ) -> None:
        self.model = model
        self.capability = capability if capability is not None else CapabilityProfile(
            max_tokens=max_tokens, json_mode=json_mode,
            capture_token_entropy=capture_token_entropy,
            generation_timeout_seconds=generation_timeout_seconds,
            context_window=context_window, avg_latency_ms=avg_latency_ms,
            enable_embedding_rag=enable_embedding_rag,
        )
        self.quality = quality if quality is not None else QualityProfile(
            samples=samples, two_pass=two_pass, plan_search=plan_search,
            prompt_variants=prompt_variants, diverse_sampling=diverse_sampling,
            enable_self_consistency=enable_self_consistency,
        )
        self.retrieval = retrieval if retrieval is not None else RetrievalProfile(
            embedding_min_similarity=embedding_min_similarity,
            embedding_calibration=embedding_calibration or {},
            fusion_method=fusion_method,
        )
        self.prompt = prompt if prompt is not None else PromptProfileSection()
        self.safety = safety if safety is not None else SafetyProfile()
        self.probed_at = probed_at
        self.capybase_version = capybase_version
        self.notes = notes if isinstance(notes, list) else (
            [str(notes)] if notes is not None else []
        )

    def __eq__(self, other: object) -> bool:
        """Structural equality over model + the five sections + metadata.

        ``ModelProfile`` is no longer a dataclass (it has a flexible dual-form
        ``__init__``), so define equality explicitly for the round-trip tests
        and any caller that compares profiles.
        """
        if not isinstance(other, ModelProfile):
            return NotImplemented
        return (
            self.model == other.model
            and self.capability == other.capability
            and self.quality == other.quality
            and self.retrieval == other.retrieval
            and self.prompt == other.prompt
            and self.safety == other.safety
            and self.probed_at == other.probed_at
            and self.capybase_version == other.capybase_version
            and self.notes == other.notes
        )

    # --- convenience accessors for the flat field names callers still use ---
    # These keep the migration source-compatible: every `profile.max_tokens` /
    # `profile.samples` / `profile.embedding_min_similarity` access still works,
    # routing to the right section. New code should prefer the sections.
    @property
    def max_tokens(self) -> int:
        return self.capability.max_tokens

    @property
    def json_mode(self) -> bool:
        return self.capability.json_mode

    @property
    def capture_token_entropy(self) -> bool:
        return self.capability.capture_token_entropy

    @property
    def generation_timeout_seconds(self) -> int:
        return self.capability.generation_timeout_seconds

    @property
    def context_window(self) -> int:
        return self.capability.context_window

    @property
    def avg_latency_ms(self) -> float:
        return self.capability.avg_latency_ms

    @property
    def enable_embedding_rag(self) -> bool:
        return self.capability.enable_embedding_rag

    @property
    def samples(self) -> int:
        return self.quality.samples

    @property
    def two_pass(self) -> bool:
        return self.quality.two_pass

    @property
    def plan_search(self) -> bool:
        return self.quality.plan_search

    @property
    def prompt_variants(self) -> bool:
        return self.quality.prompt_variants

    @property
    def diverse_sampling(self) -> bool:
        return self.quality.diverse_sampling

    @property
    def enable_self_consistency(self) -> bool:
        return self.quality.enable_self_consistency

    @property
    def embedding_min_similarity(self) -> float | None:
        return self.retrieval.embedding_min_similarity

    @embedding_min_similarity.setter
    def embedding_min_similarity(self, v: float | None) -> None:
        self.retrieval.embedding_min_similarity = v

    @property
    def embedding_calibration(self) -> dict[str, Any]:
        return self.retrieval.embedding_calibration

    @embedding_calibration.setter
    def embedding_calibration(self, v: dict[str, Any]) -> None:
        self.retrieval.embedding_calibration = _coerce_calibration(v)

    @property
    def fusion_method(self) -> str:
        return self.retrieval.fusion_method

    @fusion_method.setter
    def fusion_method(self, v: str) -> None:
        self.retrieval.fusion_method = v

    def to_dict(self) -> dict[str, Any]:
        """Serialize as nested sections + flat keys (backward compat).

        Writes both the nested ``capability``/``quality``/``retrieval``/
        ``prompt`` sections AND the legacy flat keys (max_tokens, samples,
        embedding_min_similarity, ...) so older capybase versions and any
        flat-key readers still load the file. New readers prefer the sections.
        """
        cap = asdict(self.capability)
        qual = asdict(self.quality)
        ret = asdict(self.retrieval)
        ret["embedding_calibration"] = _coerce_calibration(ret.get("embedding_calibration"))
        d: dict[str, Any] = {
            "model": self.model,
            "capability": cap,
            "quality": qual,
            "retrieval": ret,
            "prompt": self.prompt.profile.to_dict(),
            "safety": asdict(self.safety),
            # Flat keys (legacy) — mirror the sections for backward compat.
            **{k: v for k, v in cap.items()},
            **{k: v for k, v in qual.items()},
            **{k: v for k, v in ret.items()},
            "avg_latency_ms": self.capability.avg_latency_ms,
            "probed_at": self.probed_at,
            "capybase_version": self.capybase_version,
            "notes": list(self.notes or []),
        }
        return d

    def problems(self) -> list[str]:
        """All sections' problems combined. Empty ⇒ the whole profile is safe."""
        return [
            *self.capability.problems(),
            *self.quality.problems(),
            *self.retrieval.problems(),
            *self.prompt.problems(),
            *self.safety.problems(),
        ]

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ModelProfile | None":
        """Build a profile from a dict, or return None if it fails validation.

        Accepts BOTH the nested-section format (``capability``/``quality``/
        ``retrieval`` keys) and the legacy flat format (all keys at top level),
        so an existing ``model_profile.json`` loads unchanged. A section present
        in both forms prefers the nested value. Validation is per-section; an
        invalid load-bearing knob rejects the whole profile (matching the
        "corrupt profile is a no-op" contract).
        """
        notes = d.get("notes") or []
        if not isinstance(notes, list):
            notes = [str(notes)]

        # Each section reads from its nested dict if present, else the flat
        # key (backward compat with the legacy flat format). `_sec(name,
        # key)` returns the nested-section value when available, falling
        # back to flat. A section that is PRESENT but not an object
        # reaches no intake wall — every section's shape is read through
        # `_section_object`, which fails the load on it (the prompt
        # section's own raise, spelled once for the four).
        def _section_object(name: str) -> "dict[str, Any] | None":
            raw = d.get(name)
            if raw is not None and not isinstance(raw, dict):
                raise ValueError(
                    f"calibration profile {name!r} section is "
                    f"{type(raw).__name__}, not an object — a "
                    "present corrupt section fails the load, it never "
                    "loads as defaults")
            return raw

        def _sec(name: str, key: str, default: Any) -> Any:
            nested = _section_object(name)
            if nested is not None and key in nested:
                return nested[key]
            return d.get(key, default)

        cap = CapabilityProfile(
            max_tokens=_int_value("capability", "max_tokens", _sec("capability", "max_tokens", 0)),
            json_mode=_bool_value("capability", "json_mode", _sec("capability", "json_mode", True)),
            capture_token_entropy=_bool_value("capability", "capture_token_entropy", _sec("capability", "capture_token_entropy", False)),
            generation_timeout_seconds=_int_value(
                "capability", "generation_timeout_seconds",
                _sec("capability", "generation_timeout_seconds", 60)),
            context_window=_int_value("capability", "context_window", _sec("capability", "context_window", 0)),
            avg_latency_ms=_float_value("capability", "avg_latency_ms", _sec("capability", "avg_latency_ms", 0.0)),
            enable_embedding_rag=_bool_value("capability", "enable_embedding_rag", _sec("capability", "enable_embedding_rag", False)),
        )
        qual = QualityProfile(
            samples=_int_value("quality", "samples", _sec("quality", "samples", 1)),
            two_pass=_bool_value("quality", "two_pass", _sec("quality", "two_pass", False)),
            plan_search=_bool_value("quality", "plan_search", _sec("quality", "plan_search", False)),
            prompt_variants=_bool_value("quality", "prompt_variants", _sec("quality", "prompt_variants", False)),
            diverse_sampling=_bool_value("quality", "diverse_sampling", _sec("quality", "diverse_sampling", False)),
            enable_self_consistency=_bool_value("quality", "enable_self_consistency", _sec("quality", "enable_self_consistency", False)),
        )
        ret = RetrievalProfile(
            # an absent key states no floor: it must not load as the
            # config's default and so override a configured one
            embedding_min_similarity=(
                None if _sec("retrieval", "embedding_min_similarity", None) is None
                else _float_value(
                    "retrieval", "embedding_min_similarity",
                    _sec("retrieval", "embedding_min_similarity", None))),
            embedding_calibration=_coerce_calibration(_sec("retrieval", "embedding_calibration", {})),
            fusion_method=str(_sec("retrieval", "fusion_method", "") or ""),
        )
        # The prompt section: a nested dict (the PromptProfile.to_dict()
        # output). STRICT (user directive): an INVALID section fails the
        # load with the underlying message — never a silent default. A
        # MISSING section is a legacy profile: it also fails, naming the
        # fix (calibrate) — the profile is the required calibration and
        # must be complete.
        raw_prompt = d.get("prompt")
        if not isinstance(raw_prompt, dict):
            raise ValueError(
                "calibration profile has no 'prompt' section — the profile "
                "must be complete (run `capybase calibrate` to write it)")
        prompt_section = PromptProfileSection(
            profile=PromptProfile.from_dict(raw_prompt))
        # The safety section: retry budgets + escalation thresholds.
        # ABSENCE is graceful (no section, or a missing key → the
        # default); a PRESENT value that fails its intake wall fails
        # the load — the capability/quality/retrieval sections' own
        # form — and a PRESENT section whose shape is not an object
        # fails outright (`_section_object`, the rule every section
        # reads: a non-object reaches no intake wall). RR38-75 (RF-770): the
        # old blanket swallow turned ANY corrupt value (NaN, a JSON
        # true, a garbage string) into whole-section defaults with
        # problems() empty while the journaled calibration_applied
        # claimed the section applied (the operator believes 0.95 is
        # in force; 0.8 is). Merely out-of-range values still route
        # through problems().
        safety_section = SafetyProfile()
        raw_safety = _section_object("safety")
        if raw_safety is not None:
            # a missing key takes the section's own default (one
            # spelling — the fresh instance above, not re-typed numbers)
            safety_section = SafetyProfile(
                max_retries_per_unit=_int_value(
                    "safety", "max_retries_per_unit",
                    raw_safety.get(
                        "max_retries_per_unit",
                        safety_section.max_retries_per_unit)),
                max_critic_retries_per_unit=_int_value(
                    "safety", "max_critic_retries_per_unit",
                    raw_safety.get(
                        "max_critic_retries_per_unit",
                        safety_section.max_critic_retries_per_unit)),
                max_recovery_retries_per_unit=_int_value(
                    "safety", "max_recovery_retries_per_unit",
                    raw_safety.get(
                        "max_recovery_retries_per_unit",
                        safety_section.max_recovery_retries_per_unit)),
                critic_confidence_escalate_threshold=_float_value(
                    "safety", "critic_confidence_escalate_threshold",
                    raw_safety.get(
                        "critic_confidence_escalate_threshold",
                        safety_section.critic_confidence_escalate_threshold)),
            )
        profile = cls(
            model=str(d.get("model", "")),
            capability=cap,
            quality=qual,
            retrieval=ret,
            prompt=prompt_section,
            safety=safety_section,
            probed_at=str(d.get("probed_at", "")),
            capybase_version=str(d.get("capybase_version", "")),
            notes=[str(n) for n in notes],
        )
        probs = profile.problems()
        if probs:
            warnings.warn(
                f"Model profile for {profile.model!r} is invalid and will be "
                f"ignored ({'; '.join(probs)}); run `capybase calibrate`.",
                stacklevel=2,
            )
            return None
        return profile

    @classmethod
    def load(cls, path: str | Path) -> "ModelProfile | None":
        """Load a profile from JSON. STRICT (user directive 2026-09-02):
        a readable but INVALID file raises ValueError with the concrete
        problem — callers surface it as a fatal error with a clear
        message. An ABSENT or UNREADABLE file returns None (the entry
        points then fail with "no profile configured"). Silent
        degradation was the workaround class this directive removes.
        """
        p = Path(path)
        if not p.is_file():
            return None
        try:
            profile = cls.from_dict(json.loads(p.read_text(encoding="utf-8")))
        except OSError as exc:
            # RR37-47 (RR18-54): the is_file→read race and the
            # permission arm — an unreadable file is treated like an
            # absent one (None, "no profile configured"); it used to
            # raise raw, leaving the operator no message at all
            return None
        except json.JSONDecodeError as exc:
            raise ValueError(
                f"calibration profile {p} is not valid JSON: {exc}") from exc
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise ValueError(
                f"calibration profile {p} is invalid: {exc}") from exc
        # RR20-62: from_dict's problems() path warns and returns None
        # (its in-memory contract); through load that read as SILENT
        # ABSENCE — the caller then failed with 'no profile
        # configured' instead of the directive's fatal-with-reason.
        # A present-but-invalid FILE is fatal, same as malformed JSON.
        if profile is None:
            raise ValueError(
                f"calibration profile {p} is invalid (the warning "
                f"above names the concrete problems); invalid "
                f"profiles are fatal by the 2026-09-02 directive")
        return profile

    def save(self, path: str | Path) -> None:
        """Write the profile as pretty JSON, creating parent dirs.

        s27-82: ATOMIC (tmp + os.replace) — a plain write_text left a
        truncated/invalid JSON on crash/ENOSPC/Ctrl-C, and the strict
        loader then refused to run AND refused to recalibrate (the two
        commands whose job is to replace the file died on load first).
        Concurrent-reader tears are gone with the rename.
        RR25-07: the tmp name carries the PID (two processes saving
        the same profile collided on ONE fixed ``.tmp`` sibling — the
        winner's os.replace unlinked it under the loser) and a failed
        write cleans its partial tmp in ``finally`` (ENOSPC used to
        leave the partial file behind for the next run to trip on).
        RR35-25 (RF-721): the ONE shared spelling — allow_nan=False at
        the serializer seat (a bare NaN/Infinity token in the
        load-bearing profile JSON is a file any strict consumer
        rejects whole; non-finite output is a save-time error)."""
        from capybase.atomic_io import atomic_write_json
        atomic_write_json(path, self.to_dict(), indent=2)


def _coerce_calibration(value: Any) -> dict[str, Any]:
    """Defensively coerce an embeddings-calibration envelope to a plain dict.

    The envelope is a nested dict of threshold estimates + score distributions.
    A corrupt or non-dict value yields an empty dict (graceful absence), matching
    the profile's never-crash-on-load contract. We don't recurse-validation every
    leaf — only ensure the top-level is a JSON-serializable dict.
    """
    if isinstance(value, dict):
        return dict(value)
    return {}


# Knobs that a profile is allowed to override. Centralized so ``apply_profile``
# and its journaling caller agree on the exact set. Split into the capability
# knobs (probed directly) and the mechanism choices (empirically A/B-selected).
PROFILE_KNOBS = (
    "max_tokens",
    "json_mode",
    "capture_token_entropy",
    "generation_timeout_seconds",
    "context_window",
    "samples",
    "two_pass",
    "plan_search",
    "prompt_variants",
    "diverse_sampling",
    "enable_self_consistency",
)


def apply_profile(
    model_cfg: ModelConfig,
    profile: "ModelProfile | None",
    *,
    force: bool = False,
) -> tuple[ModelConfig, list[str]]:
    """Return a new ``ModelConfig`` with the profile's knobs overlaid.

    "Profile wins" — but ONLY when ``profile.model`` matches ``model_cfg.model``.
    On a name mismatch the profile is ignored (it was fit for a different model)
    and a warning is emitted so the user knows to ``capybase calibrate``.

    ``force=True`` disables the name-match gate: the caller selected this
    profile EXPLICITLY (a provider config's ``profile`` field), which is the
    documented way to reuse a calibration against a different host or model.
    A forced application of a mismatched name still emits a warning note —
    visible, but not ignored.

    Returns ``(new_config, overridden_knobs)`` where ``overridden_knobs`` lists
    the knob names actually changed by the overlay (empty when no profile or a
    name mismatch). Callers (the orchestrator) journal this list.
    """
    if profile is None:
        return model_cfg, []

    if profile.model != model_cfg.model:
        if not force:
            warnings.warn(
                f"Model profile is for {profile.model!r} but active model is "
                f"{model_cfg.model!r}; ignoring the profile. Run "
                f"`capybase calibrate` to fit it for the current model.",
                stacklevel=2,
            )
            return model_cfg, []
        warnings.warn(
            f"Applying profile for {profile.model!r} to model "
            f"{model_cfg.model!r} (explicitly selected — intentional reuse).",
            stacklevel=2,
        )

    # every knob the profile may set, read by the name the tuple gives it
    updates: dict[str, Any] = {k: getattr(profile, k) for k in PROFILE_KNOBS}
    overridden = [k for k in PROFILE_KNOBS if getattr(model_cfg, k) != updates[k]]
    # no explicit validation here: model_copy validates nothing in
    # pydantic 2 — the knobs are safe because the profile was built
    # through from_dict and problems(), which refuse an invalid knob
    # at intake
    new_cfg = model_cfg.model_copy(update=updates)
    return new_cfg, overridden


def resolve_profile_path(repo_root: str | Path, profile_path: str) -> Path:
    """Resolve a profile path relative to a repo root (mirror of
    ``ExperienceStore.for_repo``). Absolute paths pass through unchanged."""
    p = Path(profile_path)
    if not p.is_absolute():
        p = Path(repo_root) / p
    return p
