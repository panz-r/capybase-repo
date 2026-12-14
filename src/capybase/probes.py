"""Calibration probes: auto-discover a model's runtime settings.

``capybase calibrate`` calls :func:`run_calibration`, which probes the live
model endpoint through the existing ``LLMClient`` seam and returns a
:class:`~capybase.calibration_profile.ModelProfile`. The probes are pure
functions of an injectable client, so the whole suite is unit-testable with a
fake client and no network (see ``tests/test_probes.py``).

What each probe tunes, and why it's model-dependent:

- **max_tokens** — reasoning models emit long ``<think>`` chains before the
  final JSON answer. Too low → the server cuts the reply (one of the
  adapter's cut reasons, ``TRUNCATED_FINISH``) → truncated output
  → empty resolution → escalation. :func:`probe_max_tokens` walks a candidate
  ladder from small to large and stops at the first value that finishes AND
  parses to a valid candidate dict. This reuses the truncation signal the
  resolution engine already keys on (``failure_kind == "truncated"``).
- **json_mode** — ``response_format: {type: json_object}`` is sent on every
  completion, but some local servers reject it. :func:`probe_json_mode` checks
  whether a json-mode call succeeds; when not, the profile disables it and
  resolution falls back to the fenced-JSON parser.
- **capture_token_entropy** — logprobs aren't returned by every server.
  :func:`probe_logprobs` requests them once and reports whether the server
  honored the request.
- **generation_timeout_seconds** — derived from observed generation latencies
  during the max_tokens probe, with a headroom multiplier and a sane floor.

All probes degrade gracefully: a probe that can't get a usable signal returns
its conservative default rather than raising, so ``calibrate`` always produces
a profile (and the CLI reports which knobs it could not tune).
"""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import capybase
from capybase.adapters.llm_openai import (
    LLMResponse,
    TRUNCATED_FINISH,
    coerce_candidate_dict,
)
from capybase.calibration_profile import ModelProfile
from capybase.config import ModelConfig, embeddings_client_config

# Candidate max_tokens ladder, ascending. We probe small→large so the result is
# the smallest budget that yields a complete, parseable answer (no over-provision).
# 32768 is the typical ceiling for small local reasoning models.
_MAX_TOKENS_LADDER: tuple[int, ...] = (1024, 2048, 4096, 8192, 16384, 32768)

# Default settings returned when a probe can't get a clean signal. These are
# conservative (current built-in defaults) so an untunable knob never makes
# resolution WORSE than the out-of-box behavior.
_DEFAULT_MAX_TOKENS = 8192
_DEFAULT_GEN_TIMEOUT = 180
_DEFAULT_JSON_MODE = True
_DEFAULT_LOGPROBS = False

# Latency→timeout headroom: observed mean latency multiplied by this, so a model
# averaging 60s/answer gets a 180s generation deadline (with the floor applied).
# 3.0 (raised from 2.0): reasoning models' <think> chain length varies
# call-to-call far more than 2× covers, and real conflicts are larger than the
# tiny calibration probe. 3× errs toward waiting longer — the safe direction
# (a too-short deadline kills real generations mid-stream and fails silently).
_LATENCY_HEADROOM = 3.0
# Never tune below this regardless of observed latency. 180s matches the
# built-in ModelConfig default (generation_timeout_seconds) and _DEFAULT_GEN_TIMEOUT,
# so calibration never produces a WORSE timeout than the out-of-box default. The
# old floor of 60s was below what any non-trivial real conflict needs on a
# reasoning model and caused real rebases to time out (the calibration probe is
# tiny; its measured latency underestimates real conflicts by 10-100×).
_MIN_GEN_TIMEOUT = 180
# Cap on the max_tokens-scaling multiplier so a huge output budget doesn't
# produce a multi-hour timeout. The timeout scales latency by
# (real_max_tokens / probed_budget), capped here (×8): a 30s probe calibrated to
# a large budget → 30s × 3 headroom × 8 = 720s max, floored at 180s — enough for
# any real conflict without making a stuck rebase take indefinitely.
_MAX_TOKENS_TIMEOUT_SCALE = 8

# max_tokens safety margin. The binary search finds the smallest budget at which
# ONE call completed. But reasoning models emit a <think> chain whose length
# VARIES call-to-call at temperature > 0 — so the budget that fit once can
# truncate on the next run (the marginal-budget problem). We multiply the first-
# success budget by this and snap UP to the nearest ladder rung, giving headroom
# for a longer-than-average chain so real resolutions don't spuriously truncate.
_MAX_TOKENS_HEADROOM = 1.5
# An absolute ceiling we never exceed, even after headroom — small local models
# rarely benefit past this and it caps request cost/latency.
_MAX_TOKENS_CEIL = 32768


@dataclass
class ProbeResult:
    """Outcome of a single probe, for the CLI's human-readable report."""

    name: str
    ok: bool
    detail: str = ""
    # Any latency observations (ms) gathered by probes that time the model.
    latencies_ms: list[float] = field(default_factory=list)


# ---------------------------------------------------------------------------
# finish_reason helper
# ---------------------------------------------------------------------------


def _finish_reason(resp: LLMResponse) -> str:
    """Extract finish_reason from an LLMResponse, handling both shapes the
    adapter produces (streaming ``raw["_accumulated"]["finish_reason"]`` and
    non-streaming ``raw["choices"][0]["finish_reason"]``)."""
    meta = resp.raw or {}
    acc = meta.get("_accumulated")
    if isinstance(acc, dict) and acc.get("finish_reason"):
        return str(acc["finish_reason"])
    choices = meta.get("choices") or []
    if choices and isinstance(choices[0], dict):
        return str(choices[0].get("finish_reason") or "")
    return ""


def _apply_max_tokens_headroom(first_success: int) -> int:
    """Add a safety margin to the first-success budget and snap to a rung.

    The binary search finds the smallest budget at which ONE call completed.
    Reasoning models emit a ``<think>`` chain whose length VARIES call-to-call
    (especially at temperature > 0), so the budget that fit once can truncate on
    the next run. We multiply by headroom, then snap UP to the nearest ladder
    rung (or just below the ceiling) so the stored value reliably accommodates a
    longer-than-average chain. Snapping to a rung keeps values "round"/familiar.
    """
    target = int(first_success * _MAX_TOKENS_HEADROOM)
    if target >= _MAX_TOKENS_CEIL:
        return _MAX_TOKENS_CEIL
    # Snap up to the nearest ladder rung >= target.
    for rung in _MAX_TOKENS_LADDER:
        if rung >= target:
            return rung
    return _MAX_TOKENS_CEIL


# ---------------------------------------------------------------------------
# Individual probes
# ---------------------------------------------------------------------------


def _resolve_probe_messages() -> list[dict[str, str]]:
    """Build the chat messages for a tiny synthetic conflict using the REAL
    resolve prompt (``build_resolve_prompt``).

    The real prompt explicitly demands the JSON contract (``resolved_text``,
    etc.), which is what makes a probe response parseable. A hand-rolled "think
    then answer" prompt does NOT — reasoning models happily emit prose and never
    produce JSON, which would make every probe spuriously fail. Using the real
    prompt means max_tokens/json_mode/end_to_end all measure the SAME
    parseability that real resolutions require. Shared by all three probes.
    """
    from capybase.conflict_model import (
        ConflictSide, ConflictUnit, ContextBundle,
        SIDE_LABEL_BASE, SIDE_LABEL_CURRENT_UPSTREAM, SIDE_LABEL_REPLAYED)
    from capybase.resolution_engine import build_resolve_prompt

    def _side(label: str, text: str) -> ConflictSide:
        return ConflictSide(label=label, text=text)  # type: ignore[arg-type]

    unit = ConflictUnit(
        session_id="calibrate",
        step_index=0,
        path="probe.py",
        language="python",
        unit_id="probe-0",
        base=_side(SIDE_LABEL_BASE, "x = 1"),
        current=_side(SIDE_LABEL_CURRENT_UPSTREAM, "x = 2"),
        replayed=_side(SIDE_LABEL_REPLAYED, "x = 3"),
        original_worktree_text="x = 1",
    )
    prompt = build_resolve_prompt(unit, ContextBundle(primary_text=""))
    return [
        {"role": "system", "content": "You are a careful merge-resolution assistant."},
        {"role": "user", "content": prompt},
    ]


def probe_reachability(client: Any, model_cfg: ModelConfig) -> ProbeResult:
    """One tiny completion call to confirm the endpoint is up and the model name
    is accepted. Failure here means ``run_calibration`` should abort: nothing
    else can be probed if the server is unreachable."""
    messages = [
        {"role": "system", "content": "Reply with the single word: ok"},
        {"role": "user", "content": "ping"},
    ]
    try:
        resp = client.complete(
            messages,
            model=model_cfg.model,
            temperature=0.0,
            max_tokens=16,
            json_mode=False,
        )
    except Exception as exc:  # noqa: BLE001 - reachability reports, never raises
        return ProbeResult("reachability", ok=False, detail=f"request failed: {exc}")
    if not (resp.text or "").strip():
        return ProbeResult("reachability", ok=False, detail="empty response")
    return ProbeResult("reachability", ok=True, detail=f"replied: {(resp.text or '')[:40]!r}")


def _read_window_from_entry(entry: dict) -> tuple[int, str] | None:
    """Read a context window from one /v1/models model entry.

    Returns (window, source_field) when found, None when the entry carries no
    usable value. Tries the direct field aliases first (the OpenAI shape), then
    llama.cpp's nested ``meta.n_ctx`` (newer builds put the window there when
    the top-level fields are absent).
    """
    # RR35-03 (RF-711): the positive_int reader — the raw fold
    # admitted JSON Infinity (int(inf) raises OverflowError OUTSIDE
    # the probe's try: the "never raises" law's inf-shaped hole) and
    # true (the 1-token window).
    from capybase.numeric import positive_int
    for field in ("context_length", "max_context_length", "context_window"):
        val = positive_int(entry.get(field))
        if val is not None:
            return val, field
    # llama.cpp newer builds: the window lives in meta.n_ctx, not a top-level
    # field. The top-level aliases are absent on these builds, so without this
    # fallback a perfectly-capable server reports context_window=0 (disabled).
    meta = entry.get("meta")
    if isinstance(meta, dict):
        n_ctx = positive_int(meta.get("n_ctx"))
        if n_ctx is not None:
            return n_ctx, "meta.n_ctx"
    return None


def _read_window_from_props(model_cfg: ModelConfig) -> int:
    """Read the context window from llama-server's /props endpoint.

    Older single-model llama-server builds don't expose ``context_length`` in
    /v1/models at all (the field is absent, not 0). Their /props endpoint
    reports the actual server ``--ctx-size`` as
    ``default_generation_settings.params.n_ctx``. A router/multi-model build
    reports ``n_ctx: 0`` here (it doesn't know any one model's window), so a 0
    return means "not found" — never a real window. Returns 0 when /props is
    absent, unreachable, or carries no positive value.
    """
    import json
    import urllib.request

    from capybase.numeric import positive_int   # RR35-03/RF-711

    # /props is a sibling of /v1 — strip the trailing /v1 (or /v1/) from base_url.
    base = model_cfg.base_url.rstrip("/")
    if base.endswith("/v1"):
        base = base[:-3]
    url = base + "/props"
    # RR23-08: the /v1/models probe carries the Authorization header;
    # this fallback never did — a llama-server behind --api-key (or an
    # authenticating proxy) answered 401, the best-effort catch read
    # it as 0, and the calibration profile permanently shipped
    # context_window=0 (unbounded prompts into a small-window server).
    _headers = {"Accept": "application/json"}
    if getattr(model_cfg, "api_key", ""):
        _headers["Authorization"] = f"Bearer {model_cfg.api_key}"
    req = urllib.request.Request(
        url,
        headers=_headers,
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except Exception:  # noqa: BLE001 - /props is best-effort
        return 0
    if not isinstance(raw, dict):
        return 0
    settings = raw.get("default_generation_settings")
    if not isinstance(settings, dict):
        return 0
    # params is null on router builds (n_ctx is also at top level as 0 there);
    # only a real params dict with a positive n_ctx is a usable window.
    params = settings.get("params")
    if isinstance(params, dict):
        n_ctx = positive_int(params.get("n_ctx"))
        if n_ctx is not None:
            return n_ctx
    # s27-93: this desktop's single-model build reports the window at
    # default_generation_settings.n_ctx (8192 on the gemma slot) with
    # params null — the old read returned 0 here, disabling prompt
    # trimming for every profile calibrated against it.
    n_ctx = positive_int(settings.get("n_ctx"))
    if n_ctx is not None:
        return n_ctx
    return 0


def probe_context_window(model_cfg: ModelConfig) -> tuple[ProbeResult, int]:
    """Discover the model's context window from the server.

    Tries three sources in order (each a cheap GET, no generation slot):

    1. ``/v1/models`` — the model entry's ``context_length`` /
       ``max_context_length`` / ``context_window`` field (the OpenAI shape).
    2. ``/v1/models`` — llama.cpp's nested ``meta.n_ctx`` (newer builds expose
       the window here when the top-level fields are absent).
    3. ``/props`` — ``default_generation_settings.params.n_ctx`` (older single-
       model llama-server builds that don't populate /v1/models' fields at all).

    The fallbacks matter because llama.cpp is inconsistent across builds: a
    router build puts the window in ``meta.n_ctx`` (32768 on VT3B), an older
    single-model build only in /props (8192 on E4B), and the bare top-level
    fields are absent on both. Without them, two real servers report
    ``context_window=0`` (trimming disabled) — silently unbounded.

    Returns ``(ProbeResult, context_window_tokens)``. On any failure — endpoint
    missing, the field absent everywhere, the model not listed, a network error
    — returns ``(ok=False, 0)``. A 0 window means "unknown/disabled": the
    resolve prompt is sent unbounded (no trimming), the backward-compatible
    default. Never raises; mirrors :func:`probe_embeddings`'s report-don't-abort
    contract.
    """
    import json
    import urllib.request

    url = model_cfg.base_url.rstrip("/") + "/models"
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {model_cfg.api_key}",
        },
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001 - report, never abort calibrate
        # /v1/models unreachable — still try /props before giving up.
        props_window = _read_window_from_props(model_cfg)
        if props_window > 0:
            return ProbeResult(
                "context_window", ok=True,
                detail=f"{model_cfg.model!r} n_ctx={props_window} (/props; "
                       f"/v1/models unreachable: {exc})",
            ), props_window
        return ProbeResult(
            "context_window", ok=False,
            detail=f"/v1/models unreachable: {exc}",
        ), 0

    # The OpenAI shape is {"data": [{"id": ..., "context_length": N}, ...]}.
    # Some servers use a top-level list; tolerate both.
    models = raw.get("data") if isinstance(raw, dict) else raw
    if isinstance(models, list):
        for entry in models:
            if not isinstance(entry, dict):
                continue
            if entry.get("id") != model_cfg.model:
                continue
            # Found the model — read its window (direct fields then meta.n_ctx).
            hit = _read_window_from_entry(entry)
            if hit is not None:
                window, field = hit
                return ProbeResult(
                    "context_window", ok=True,
                    detail=f"{model_cfg.model!r} context_length={window} ({field})",
                ), window
            # The model is listed but carries no window field. Try /props as a
            # fallback (older single-model build) before declaring failure.
            props_window = _read_window_from_props(model_cfg)
            if props_window > 0:
                return ProbeResult(
                    "context_window", ok=True,
                    detail=f"{model_cfg.model!r} n_ctx={props_window} (/props)",
                ), props_window
            return ProbeResult(
                "context_window", ok=False,
                detail=f"{model_cfg.model!r} listed but no context_length field; "
                       f"set [model] context_window manually",
            ), 0
        not_found = True
    else:
        not_found = True

    # Model not in /v1/models (or no model list at all). As a last resort, try
    # /props — a single-model server may still report n_ctx there even when the
    # /v1/models list is empty or missing our model by id.
    props_window = _read_window_from_props(model_cfg)
    if props_window > 0:
        return ProbeResult(
            "context_window", ok=True,
            detail=f"{model_cfg.model!r} n_ctx={props_window} (/props)",
        ), props_window
    if not_found:
        # Distinguish "no model list" from "model not listed" for the message.
        if not isinstance(models, list):
            return ProbeResult(
                "context_window", ok=False,
                detail="/v1/models returned no model list",
            ), 0
        return ProbeResult(
            "context_window", ok=False,
            detail=f"{model_cfg.model!r} not found in /v1/models; "
                   f"set [model] context_window manually",
        ), 0
    return ProbeResult(
        "context_window", ok=False,
        detail="/v1/models returned no model list",
    ), 0


def probe_max_tokens(client: Any, model_cfg: ModelConfig) -> tuple[ProbeResult, int, list[float], int]:
    """Walk the max_tokens ladder and return (result, best_max_tokens, latencies, first_success_budget).

    Success at a rung = a reply the server did not cut (none of the
    adapter's ``TRUNCATED_FINISH``) AND the output parses to a
    candidate dict. Stops at the first success (smallest sufficient budget).
    Records wall-clock latency for each successful rung. If no rung succeeds,
    falls back to the built-in default and marks the probe not-ok.

    Returns ``first_success_budget`` (the smallest rung that succeeded, BEFORE
    headroom) so the timeout derivation can scale latency by the ratio of the
    real ``best_max_tokens`` to the budget at which latency was actually
    measured. 0 when no rung succeeded (latency wasn't measured).
    """
    messages = _resolve_probe_messages()
    latencies: list[float] = []
    tried: list[int] = []
    errors: list[str] = []   # RR17-56: transport failures named, not
    #                       # flattened into 'no parseable answer' —
    #                       # an auth expiry read as a budget problem
    for budget in _MAX_TOKENS_LADDER:
        tried.append(budget)
        t0 = time.monotonic()
        try:
            resp = client.complete(
                messages,
                model=model_cfg.model,
                temperature=model_cfg.temperature,
                max_tokens=budget,
                # Probe with json_mode OFF: max_tokens discovery must not be
                # gated on json_mode support (a server that rejects
                # response_format would otherwise make every rung "fail"). The
                # real resolve prompt still demands JSON, so the parseability
                # check (coerce_candidate_dict) is meaningful without it.
                json_mode=False,
            )
        except Exception as exc:  # noqa: BLE001 - try next rung
            errors.append(f"{budget}: {type(exc).__name__}: "
                          f"{str(exc)[:60]}")
            continue
        elapsed_ms = (time.monotonic() - t0) * 1000.0
        finish = _finish_reason(resp)
        if finish in TRUNCATED_FINISH:
            continue  # truncated: budget too small, climb the ladder
        # Parseability check: a non-truncated answer must yield a candidate dict.
        data, _warnings = coerce_candidate_dict(resp.text or "")
        if not data or "resolved_text" not in data:
            continue  # didn't produce capybase JSON at all
        latencies.append(elapsed_ms)
        # Apply a safety margin: one success at `budget` doesn't guarantee
        # budget fits every run (reasoning chains vary at temp > 0). Multiply up
        # and snap to the nearest ladder rung so real resolutions have headroom.
        first_success = budget
        recommended = _apply_max_tokens_headroom(first_success)
        return (
            ProbeResult(
                "max_tokens",
                ok=True,
                detail=(
                    f"smallest sufficient budget: {first_success}; "
                    f"with {int((_MAX_TOKENS_HEADROOM - 1) * 100)}% headroom -> "
                    f"{recommended} (tried {tried})"
                ),
                latencies_ms=latencies,
            ),
            recommended,
            latencies,
            first_success,
        )
    return (
        ProbeResult(
            "max_tokens",
            ok=False,
            detail=f"no rung produced a complete parseable answer "
            f"(tried {tried}"
            + (f"; errors {errors[-3:]}" if errors else "")
            + f"); falling back to {_DEFAULT_MAX_TOKENS}",
            latencies_ms=latencies,
        ),
        _DEFAULT_MAX_TOKENS,
        latencies,
        0,
    )


def probe_json_mode(client: Any, model_cfg: ModelConfig) -> ProbeResult:
    """Detect whether the server accepts ``response_format: json_object`` and the
    model still emits parseable JSON under it. A 4xx/exception or unparseable
    output means json_mode should be disabled (resolution then relies on the
    fenced-JSON parser).

    Uses the REAL resolve prompt (which demands JSON) so parseability is judged
    against the same bar as a real resolution — not a hand-rolled prompt where a
    reasoning model might emit prose. Uses the full tuned budget so a long
    ``<think>`` chain isn't truncated before the JSON answer."""
    messages = _resolve_probe_messages()
    try:
        resp = client.complete(
            messages,
            model=model_cfg.model,
            temperature=model_cfg.temperature,
            max_tokens=model_cfg.max_tokens,
            json_mode=True,
        )
    except Exception as exc:  # noqa: BLE001 - server rejects response_format
        return ProbeResult("json_mode", ok=False, detail=f"json_mode rejected: {exc}")
    data, _w = coerce_candidate_dict(resp.text or "")
    if not data or "resolved_text" not in data:
        return ProbeResult(
            "json_mode",
            ok=False,
            detail="json_mode accepted but output unparseable; disabling",
        )
    return ProbeResult("json_mode", ok=True, detail="server honors response_format")


def probe_logprobs(client: Any, model_cfg: ModelConfig) -> ProbeResult:
    """Detect whether the server returns per-token logprobs. We can't force
    logprobs through the public ``complete`` signature, so this relies on the
    client already being configured to request them (the real adapter does via
    ``capture_token_entropy``). Supported iff the response carries entropy."""
    messages = [
        {"role": "system", "content": "Reply with a short JSON object."},
        {"role": "user", "content": "ping"},
    ]
    try:
        resp = client.complete(
            messages,
            model=model_cfg.model,
            temperature=0.0,
            max_tokens=min(model_cfg.max_tokens, 256),
            json_mode=False,
        )
    except Exception as exc:  # noqa: BLE001 - logprobs are optional
        return ProbeResult("logprobs", ok=False, detail=f"request failed: {exc}")
    if resp.mean_token_entropy is not None:
        return ProbeResult(
            "logprobs", ok=True, detail=f"entropy available ({resp.mean_token_entropy:.3f})"
        )
    return ProbeResult("logprobs", ok=False, detail="server returned no logprobs")


def probe_embeddings(
    model_cfg: ModelConfig,
    *,
    embeddings_model: str = "",
    embeddings_base_url: str = "",
) -> ProbeResult:
    """Detect whether the server serves the ``/v1/embeddings`` endpoint.

    Uses a fresh ``OpenAIEmbeddingsClient`` (distinct from the completion client)
    and the existing capability helper. Supported iff a probe text embeds to a
    non-empty vector. When supported, the profile enables embedding RAG (semantic
    retrieval over past resolutions, when not (the common case for
    a llama-server started without ``--embeddings``), RAG stays lexical (BM25).

    ``embeddings_model`` is the embedding model name to send. On a multi-model
    llama-server (a completion slot + a separate ``--embeddings`` slot), the
    embeddings endpoint only accepts the EMBEDDING model's id/alias, NOT the
    completion model's — so sending ``model_cfg.model`` here gets a 400 "model
    not found". When ``embeddings_model`` is set, the probe uses it; otherwise it
    falls back to the completion model name (correct for a single-model server
    that also embeds).

    ``embeddings_base_url`` is the embeddings endpoint's host, when it differs
    from the completion model's (``memory.embeddings_base_url``). Both
    overrides go through the config module's ``embeddings_client_config()``
    — the same
    derivation the run-time retriever uses — so the capability verdict
    describes the endpoint the run embeds against, not the completion host.
    """
    from capybase.memory.embeddings import OpenAIEmbeddingsClient, probe_embeddings_support

    emb_cfg = embeddings_client_config(
        model_cfg,
        embeddings_model=embeddings_model,
        embeddings_base_url=embeddings_base_url,
    )
    try:
        client = OpenAIEmbeddingsClient(emb_cfg)
        supported = probe_embeddings_support(client)
    except Exception as exc:  # noqa: BLE001 - unsupported = BM25, never abort calibrate
        return ProbeResult("embeddings", ok=False, detail=f"probe failed: {exc}")
    if supported:
        return ProbeResult("embeddings", ok=True, detail="server serves /v1/embeddings")
    return ProbeResult(
        "embeddings", ok=False,
        detail="endpoint does not support embeddings (start llama-server with --embeddings)",
    )


def probe_end_to_end(client: Any, model_cfg: ModelConfig) -> ProbeResult:
    """Confirm the model can produce a complete, parseable candidate for a tiny
    synthetic conflict via the REAL resolve prompt path. This is the strongest
    signal that capybase's schema is achievable on this model at all."""
    messages = _resolve_probe_messages()
    try:
        resp = client.complete(
            messages,
            model=model_cfg.model,
            temperature=model_cfg.temperature,
            max_tokens=model_cfg.max_tokens,
            json_mode=model_cfg.json_mode,
        )
    except Exception as exc:  # noqa: BLE001 - end-to-end reports, never raises
        return ProbeResult("end_to_end", ok=False, detail=f"request failed: {exc}")
    finish = _finish_reason(resp)
    if finish in TRUNCATED_FINISH:
        return ProbeResult("end_to_end", ok=False,
                           detail=f"truncated (finish_reason={finish})")
    data, _w = coerce_candidate_dict(resp.text or "")
    if not data or not data.get("resolved_text"):
        return ProbeResult("end_to_end", ok=False, detail="did not parse to resolved_text")
    return ProbeResult("end_to_end", ok=True, detail="model produced a valid candidate")


# ---------------------------------------------------------------------------
# Structured capability probe (adaptive calibration §5): measures CoT length,
# JSON success rate, and instruction-following to drive factor selection + early-exit
# ---------------------------------------------------------------------------


@dataclass
class ModelCapability:
    """Structured capability signals from the pre-calibration probe.

    Advisory data that drives (1) adaptive factor selection — WHICH factors the
    two-phase DOE screens — and (2) the early-exit for near-perfect models. Not
    a profile section; lives on the CalibrationReport as diagnostic context.
    """

    json_success_rate: float = 0.0   # fraction of probe calls that parsed to resolved_text
    mean_cot_chars: int = 0          # mean response-text length across probe calls
    is_thinking_model: bool = False  # <think>/</think> tags detected
    follows_instructions: bool = True  # no conflict markers in any response
    n_samples: int = 0               # how many calls were made
    # Corpus spot-check (feedback: early-exit was too aggressive — the trivial
    # probe only checks parseability, never correctness). A small stratified
    # sample of REAL corpus conflicts is resolved under the default config and
    # scored against their expected_text. ``corpus_correct_rate`` is the fraction
    # correct; it gates ``is_strong_model`` so a model that merely emits valid
    # JSON (but gets merges wrong) does NOT skip the DOE — as E2B demonstrated
    # (100% parseability, 80% real-correctness; the DOE found diverse_sampling
    # lifted it to 15/15).
    corpus_correct_rate: float = 0.0
    corpus_spotcheck_n: int = 0

    @property
    def is_strong_model(self) -> bool:
        """A near-perfect model: highly parseable AND highly correct on real
        conflicts. Triggers the early-exit (skip the DOE, lock in baseline).

        Both conditions are required: ``json_success_rate`` alone is necessary
        but not sufficient — a model can emit valid JSON with wrong merges.
        The ``corpus_correct_rate`` gate (from the spot-check) ensures the DOE
        only skips when the model is genuinely near-perfect on real conflicts,
        leaving no room for the DOE to find improvements."""
        return (
            self.json_success_rate >= 0.95
            and self.follows_instructions
            and not self.is_thinking_model
            and self.corpus_correct_rate >= 0.95
        )


def _corpus_spotcheck_conflicts():
    """A stratified 3-conflict sample from CALIBRATION_CONFLICTS for the spot-check.

    Picks one conflict of each shape so the spot-check isn't biased toward one
    merge pattern:
    - **combine**: both sides add distinct elements (union-merge pattern).
    - **pick**: semantically-incompatible same-line edit (the model must choose).
    - **structural**: multi-line structural merge (indentation/field complexity).

    Deterministic (fixed titles, not random) so calibration is reproducible.
    Falls back to the first 3 conflicts if the named titles aren't found (keeps
    it robust to corpus edits)."""
    from capybase.calibration_corpus import CALIBRATION_CONFLICTS

    by_title = {c.title: c for c in CALIBRATION_CONFLICTS}
    picks = []
    for title in ("list-combine", "same-line-pick", "rust-struct-fields"):
        if title in by_title:
            picks.append(by_title[title])
    if len(picks) < 3:
        # Fallback: fill from the head of the corpus (robust to renames).
        picks = list(CALIBRATION_CONFLICTS[:3])
    return picks


def probe_capabilities_detailed(
    client: Any, model_cfg: ModelConfig, *, n_samples: int = 5
) -> tuple[ProbeResult, ModelCapability]:
    """Run N quick resolve-prompt calls and measure structured capability signals.

    Replaces the single-shot binary end-to-end probe with an N-of-M diagnostic
    that captures: JSON success rate (fraction that parse to resolved_text),
    CoT length (mean response length + thinking-tag detection), and
    instruction-following (whether conflict markers leak into responses). These
    signals drive the adaptive factor selection and the early-exit.

    Uses the REAL resolve prompt (same as probe_end_to_end) so the parseability
    bar matches real resolutions. Degrades gracefully: any call failure counts
    as a miss (not a crash). Returns ``(ProbeResult, ModelCapability)``.
    """
    from capybase.adapters.parsers import contains_markers as _has_markers

    messages = _resolve_probe_messages()
    cap = ModelCapability(n_samples=n_samples)
    successes = 0
    total_chars = 0
    saw_think_tag = False
    leaked_markers = False

    for _ in range(n_samples):
        try:
            resp = client.complete(
                messages,
                model=model_cfg.model,
                temperature=model_cfg.temperature,
                max_tokens=model_cfg.max_tokens,
                json_mode=model_cfg.json_mode,
            )
        except Exception:  # noqa: BLE001 - a failed call is a miss
            continue
        text = resp.text or ""
        total_chars += len(text)
        if "<think>" in text.lower() or "</think>" in text.lower():
            saw_think_tag = True
        if _has_markers(text):
            leaked_markers = True
        data, _w = coerce_candidate_dict(text)
        if (data and data.get("resolved_text")
                and _finish_reason(resp) not in TRUNCATED_FINISH):
            successes += 1

    cap.json_success_rate = successes / n_samples if n_samples else 0.0
    cap.mean_cot_chars = int(total_chars / n_samples) if n_samples else 0
    cap.is_thinking_model = saw_think_tag
    cap.follows_instructions = not leaked_markers

    # --- Corpus spot-check: resolve a few REAL conflicts and score correctness.
    # The parseability probe above uses a trivial unresolvable conflict (x=1/2/3)
    # that only checks "does the model emit JSON?", never "is the merge RIGHT?".
    # A model can score 100% parseable yet fail badly on real merges (E2B did:
    # 100% parseable, 80% correct — the DOE found diverse_sampling lifted it to
    # 15/15). The spot-check resolves 3 stratified corpus conflicts under the
    # default config and scores them against expected_text, so ``is_strong_model``
    # fires only when the model is genuinely near-perfect on BOTH axes.
    from capybase.conflict_model import ContextBundle
    from capybase.quality import score_candidate

    spotcheck = _corpus_spotcheck_conflicts()
    spot_correct = 0
    for conflict in spotcheck:
        try:
            winner, _lat = _resolve_under_config(
                client, model_cfg, conflict, ContextBundle(primary_text=""),
            )
        except Exception:  # noqa: BLE001 - a failed resolve is a miss
            continue
        if winner is None:
            continue
        cs = score_candidate(winner, conflict)
        if cs.correct:
            spot_correct += 1
    cap.corpus_spotcheck_n = len(spotcheck)
    cap.corpus_correct_rate = spot_correct / len(spotcheck) if spotcheck else 0.0

    detail = (
        f"json_success={cap.json_success_rate:.0%} ({successes}/{n_samples}), "
        f"mean_chars={cap.mean_cot_chars}, "
        f"thinking_model={cap.is_thinking_model}, "
        f"follows_instructions={cap.follows_instructions}, "
        f"corpus_correct={cap.corpus_correct_rate:.0%} "
        f"({spot_correct}/{cap.corpus_spotcheck_n} spot-check)"
    )
    return ProbeResult("capabilities", ok=True, detail=detail), cap


# ---------------------------------------------------------------------------
# Mechanism + profile settings: the knobs probe_two_phase A/B-selects
# ---------------------------------------------------------------------------


@dataclass
class MechanismChoices:
    """The generation-mechanism settings selected by :func:`probe_two_phase`.

    Mirrors the ModelConfig fields they overlay. The constructor defaults to
    the built-in behavior (samples=1, everything off), but an instance
    routinely carries the base configuration instead — the values the probes
    ran with, which no calibration measured — because every keep path records
    that seed rather than fresh defaults.
    """

    samples: int = 1
    two_pass: bool = False
    plan_search: bool = False
    prompt_variants: bool = False
    diverse_sampling: bool = False
    enable_self_consistency: bool = False


def _base_mechanism_kwargs(model_cfg: ModelConfig) -> dict:
    """The BASE config's six mechanism fields, as kwargs for
    :class:`MechanismChoices` and ``ModelProfile`` — the configuration the
    probes actually ran with. Every keep path records this seed instead of
    fresh defaults: the saved profile is applied OVER the TOML at run time,
    so a default-seeded keep silently downgrades a tuned config (samples=3
    read back as 1, two_pass=true as false) on exactly the runs that
    decided nothing about the mechanisms.
    """
    return {
        "samples": model_cfg.samples, "two_pass": model_cfg.two_pass,
        "plan_search": model_cfg.plan_search,
        "prompt_variants": model_cfg.prompt_variants,
        "diverse_sampling": model_cfg.diverse_sampling,
        "enable_self_consistency": model_cfg.enable_self_consistency,
    }


def _resolve_under_config(
    client: Any, model_cfg: ModelConfig, conflict, context
) -> tuple[Any, float]:
    """Resolve one conflict under ``model_cfg`` and return (winner_candidate, latency_ms).

    Mirrors the orchestrator's OUTER VALIDATED LOOP (S28-129): ``samples``
    is an upper limit — the mirror draws ONE candidate per iteration and
    scores it against the conflict's blessed expected text; the first
    correct draw exits early (a wrong draw costs one request, not N), and
    the ceiling bounds the spend. Self-consistency is the explicit batch
    exception: majority voting needs the full set, so that path draws all
    N upfront and returns the vote winner (unchanged semantics). Known
    approximation: production iterations 2+ are repair-framed (validator
    feedback), the mirror redraws the same prompt — same candidates and
    cost model, different framing.
    """
    from capybase.quality import score_candidate
    from capybase.resolution_engine import ResolutionEngine

    engine = ResolutionEngine(model_cfg, client=client)
    t0 = time.monotonic()

    if model_cfg.enable_self_consistency:
        # Batch exception (vote needs the full set). propose_with_consensus
        # returns (candidates, report) — unpack so the winner extraction is
        # uniform (the "eval error" that once silenced the A/B).
        n = max(1, model_cfg.samples)
        candidates, _report = engine.propose_with_consensus(
            conflict.unit, context, n_samples=n,
        )
        latency_ms = (time.monotonic() - t0) * 1000.0
        winner = candidates[0] if candidates else None
        return winner, latency_ms

    # Lazy validated draws: early exit on the first CORRECT candidate; the
    # last non-empty draw is returned when none correct (scored as a miss,
    # matching production's escalation-with-candidate).
    winner = None
    for _ in range(max(1, model_cfg.samples)):
        if model_cfg.two_pass:
            candidates = engine.propose_two_pass(
                conflict.unit, context, n_samples=1,
                temperature=model_cfg.sampling_temperature,
            )
        else:
            candidates = engine.propose(
                conflict.unit, context, n_samples=1)
        if not candidates:
            continue
        winner = candidates[0]
        if score_candidate(winner, conflict).correct:
            break
    latency_ms = (time.monotonic() - t0) * 1000.0
    return winner, latency_ms



def _compare_quality(a: Any, b: Any) -> int:
    """Compare two SettingScores on correctness then proxy ONLY (no latency).

    Used for the enable decision: a mechanism turns on only if it improves
    correctness or the validator-proxy sum. Latency is deliberately excluded —
    it's a noisy signal (especially on near-instant error paths) and must never
    enable a mechanism on its own. Use the full ``compare_scores`` only when
    latency is a legitimate tiebreaker (e.g. reporting)."""
    if a.n_correct != b.n_correct:
        return (a.n_correct > b.n_correct) - (a.n_correct < b.n_correct)
    if a.proxy_sum != b.proxy_sum:
        return (a.proxy_sum > b.proxy_sum) - (a.proxy_sum < b.proxy_sum)
    return 0


# Candidate mechanisms to A/B. Each entry: (field_name, default_value). The probe
# compares config-with-mechanism-ON vs config-with-it-OFF at the chosen sample
# count and keeps ON only if it strictly improves the corpus score.
_CANDIDATE_MECHANISMS: tuple[tuple[str, Any], ...] = (
    ("two_pass", False),
    ("plan_search", False),
    ("prompt_variants", False),
    ("diverse_sampling", False),
    ("enable_self_consistency", False),
)

# The sample count used when evaluating multi-sample mechanisms. Small enough to
# keep calibration bounded (each eval resolves the whole corpus N times), large
# enough that self-consistency/variants have samples to agree over.
_MECHANISM_EVAL_SAMPLES = 3

# Minimum corpus size below which mechanism A/B selection is refused. With a
# small corpus a single noisy case can flip a mechanism on/off (n_correct is an
# integer in [0, len(corpus)]), so below this floor ``probe_two_phase`` leaves
# ALL multi-sample mechanisms off (samples=1) and records why — it does not
# guess. Bumping the corpus past this floor re-enables selection automatically.
_MIN_CORPUS_FOR_MECHANISM_SELECTION = 15



# ---------------------------------------------------------------------------
# Two-phase screening design (replaces the independent A/B probes)
# ---------------------------------------------------------------------------


def _two_phase_factors(
    base_cfg: ModelConfig,
    *,
    capabilities: "ModelCapability | None" = None,
    force_factors: tuple[str, ...] = (),
) -> list:
    """The factor set Phase 1 screens, adaptively chosen from the model's
    measured capabilities.

    Every factor is sampled at two levels (low/high) by the fractional-factorial
    design. The mechanism levels are derived from the base config's current
    values so the screening explores VARIATIONS of the known-good config: the
    'low' level is the current setting, the 'high' level is the alternative.

    ``capabilities`` (from :func:`probe_capabilities_detailed`) adapts WHICH
    factors are screened to the model's actual weaknesses (feedback §5):
    - Low JSON success (< 0.5) → include output_layout + rule_emphasis (formatting
      matters when the model is escaping-broken).
    - Thinking model (CoT detected) → include instruction_position, example_limit,
      samples (structure + budget matter for verbose reasoners).
    - Strong model (high success, not thinking) → minimal set (samples,
      diverse_sampling); don't waste runs on factors that won't move.

    ``force_factors`` (from ``--enable-factor``) forces specific factors in
    regardless of the capability signals, for manual exploration.
    """
    from capybase.calibration_design import Factor
    from capybase.prompt_profile import (
        ConflictSummaryMode, HistoryFraming, InstructionPosition, OutputLayout,
        ParseRepairMode, PromptProfile, RetrySchedule, RuleEmphasis, SideOrdering,
    )

    # Build the full factor catalog; we select from it based on capabilities.
    # The three new axes (rule_emphasis, conflict_summary_mode, side_ordering)
    # are opt-in via --enable-factor or the low-JSON-success branch; they're NOT
    # in the default set to keep the DOE bounded (≤7 factors → 16 runs).
    all_factors = {
        "output_layout": Factor("output_layout",
                                OutputLayout.JSON_V6, OutputLayout.MARKDOWN_CODE),
        "instruction_position": Factor("instruction_position",
                                       InstructionPosition.BOTTOM, InstructionPosition.TOP_HEAVY),
        "history_framing": Factor("history_framing",
                                  HistoryFraming.UNTRUSTED, HistoryFraming.NEUTRAL),
        "example_limit": Factor("example_limit", 2, 1),
        "samples": Factor("samples", max(1, base_cfg.samples),
                          max(_MECHANISM_EVAL_SAMPLES, base_cfg.samples)),
        "diverse_sampling": Factor("diverse_sampling",
                                   bool(base_cfg.diverse_sampling), not bool(base_cfg.diverse_sampling)),
        "prompt_variants": Factor("prompt_variants",
                                  bool(base_cfg.prompt_variants), not bool(base_cfg.prompt_variants)),
        # New axes (feedback §3.1) — opt-in only:
        "rule_emphasis": Factor("rule_emphasis", RuleEmphasis.PLAIN, RuleEmphasis.FORMATTED),
        "conflict_summary_mode": Factor("conflict_summary_mode",
                                        ConflictSummaryMode.FULL, ConflictSummaryMode.INTENT_ONLY),
        "side_ordering": Factor("side_ordering",
                                SideOrdering.CURRENT_FIRST, SideOrdering.BASE_FIRST),
        # self_consistency as a DOE factor (feedback §3.2): opt-in via
        # --enable-factor or when capabilities signal semantic disagreements.
        # low is the CURRENT setting, like its two sibling mechanisms —
        # a hard-coded off low measures a tuned-on mechanism off in the
        # screening's low arm and in every later-epoch inherited point
        "enable_self_consistency": Factor(
            "enable_self_consistency",
            bool(base_cfg.enable_self_consistency),
            not bool(base_cfg.enable_self_consistency)),
        # Mechanism-factor parity (feedback §3.2):
        "parse_repair_mode": Factor("parse_repair_mode",
                                    ParseRepairMode.AUTO_REPAIR, ParseRepairMode.STRICT),
        "retry_schedule": Factor("retry_schedule",
                                 RetrySchedule.STANDARD, RetrySchedule.LIGHT),
    }

    # Default: screen the standard 7 factors (backward compat when no
    # capabilities given). The three new axes (rule_emphasis,
    # conflict_summary_mode, side_ordering) are opt-in via --enable-factor or
    # the capability-driven branches below; they're NOT in the default set to
    # keep the DOE bounded (≤8 factors → 16 runs via the Res-IV design).
    selected: set[str] = {
        "output_layout", "instruction_position", "history_framing",
        "example_limit", "samples", "diverse_sampling", "prompt_variants",
    }

    if capabilities is not None:
        selected.clear()
        # Always include the core mechanism levers.
        selected |= {"samples", "diverse_sampling"}
        if capabilities.json_success_rate < 0.5:
            # The model struggles with JSON — the layout + rule formatting matter.
            selected |= {"output_layout", "instruction_position"}
        elif capabilities.is_thinking_model:
            # A verbose reasoner — structure + budget + few-shot density matter.
            selected |= {"instruction_position", "example_limit", "samples",
                         "output_layout", "history_framing"}
        elif capabilities.json_success_rate >= 0.8:
            # A strong model — minimal set; don't waste runs.
            pass  # just the core {samples, diverse_sampling}
        else:
            # Middle ground — screen the standard prompt axes.
            selected |= {"output_layout", "instruction_position", "example_limit"}

    # Force-in factors from --enable-factor.
    selected |= set(force_factors)

    # Preserve a stable ordering (prompt axes first, then mechanism, then the
    # new opt-in axes) for deterministic design-matrix construction.
    order = [
        "output_layout", "instruction_position", "history_framing",
        "example_limit", "samples", "diverse_sampling", "prompt_variants",
        "enable_self_consistency",
        "rule_emphasis", "conflict_summary_mode", "side_ordering",
        "parse_repair_mode", "retry_schedule",
    ]
    # RR35-07 (RF-714): a DEGENERATE factor (low == high) is refused
    # at the builder — the samples axis pinned Factor(s, s) whenever
    # the configured samples >= 3 (both max() clamps land on the same
    # value); the grouping checks == high FIRST, so every point fell
    # into highs, lows sat empty, mean_lo = 0.0, and the <2 fallback
    # shipped effect = mean(all scores) and |t| = mean as REAL
    # evidence for a factor that never varied — Phase-2 budget
    # misrouting and a fabricated decisions-string verdict.
    out_factors = [all_factors[name] for name in order
                   if name in selected
                   and all_factors[name].low != all_factors[name].high]
    return out_factors


#: RR61-08: the factor vocabulary's ONE encoding table — the catalog
#: above defines WHAT is screened; this table encodes HOW each axis
#: lands ("cfg" mutates ModelConfig, "profile" a PromptProfile field,
#: with the coercer the old hand-listings applied). Both
#: _apply_design_point and _decode_point iterate it: adding a 14th
#: axis is one catalog entry + one row here, and the drift class the
#: triple enumeration carried (an axis screened but never applied, or
#: measured but whose winner silently fails to adopt) is gone.
_FACTOR_ENCODERS: dict = {
    "samples": ("cfg", "samples", int),
    "diverse_sampling": ("cfg", "diverse_sampling", bool),
    "prompt_variants": ("cfg", "prompt_variants", bool),
    "enable_self_consistency": ("cfg", "enable_self_consistency", bool),
    "output_layout": ("profile", "output_layout", None),
    "instruction_position": ("profile", "instruction_position", None),
    "history_framing": ("profile", "history_framing", None),
    "example_limit": ("profile", "example_limit", int),
    "rule_emphasis": ("profile", "rule_emphasis", None),
    "conflict_summary_mode": ("profile", "conflict_summary_mode", None),
    "side_ordering": ("profile", "side_ordering", None),
    "parse_repair_mode": ("profile", "parse_repair_mode", None),
    "retry_schedule": ("profile", "retry_schedule", None),
}


def _encode_factor_levels(levels: dict) -> tuple[dict, dict]:
    """Split a design point's levels by the encoding table: the
    (coerced) ModelConfig updates and the PromptProfile field
    overrides. Un-tabled names pass through untouched to neither
    half (the catalog's own names all table)."""
    cfg_updates: dict = {}
    profile_levels: dict = {}
    for name, value in levels.items():
        enc = _FACTOR_ENCODERS.get(name)
        if enc is None:
            continue
        kind, key, coerce = enc
        if coerce is not None:
            value = coerce(value)
        if kind == "cfg":
            cfg_updates[key] = value
        else:
            profile_levels[key] = value
    return cfg_updates, profile_levels


def _apply_design_point(
    base_cfg: ModelConfig, point
) -> tuple[ModelConfig, "PromptProfile"]:
    """Encode a DesignPoint's levels onto a (ModelConfig, PromptProfile).

    The design point carries the factor settings for one experimental run; this
    applies them to a fresh copy of the base config + a fresh PromptProfile.
    Mechanism/sampling axes mutate the ModelConfig; prompt axes mutate the
    PromptProfile (and the process-global active profile is set so the engine
    renders under it).
    """
    from capybase.prompt_profile import PromptProfile, set_active_profile

    levels = point.levels
    # RR61-08: both encoders ride the ONE table — the mechanism
    # axes land on ModelConfig, the prompt axes on PromptProfile
    # (whose constructor defaults ARE the unset-axis fallbacks).
    cfg_updates, profile_levels = _encode_factor_levels(levels)
    cfg = base_cfg.model_copy(update=cfg_updates) if cfg_updates else base_cfg
    profile = PromptProfile(**profile_levels)
    set_active_profile(profile if profile != PromptProfile() else None)
    return cfg, profile


# ---------------------------------------------------------------------------
# Multi-fidelity epoch calibration: anytime, haltable, successive refinement
# (replaces the fixed two-phase batch with a sequence of cheap-to-deep epochs)
# ---------------------------------------------------------------------------


# How many configurations survive into Epoch 2 (carried forward from Epoch 1's
# top performers, alongside the factorial on the top-3 factors). Keeps the
# epoch-2 pool bounded while guaranteeing the epoch-1 best isn't dropped before
# it can be re-evaluated at higher fidelity.
_EPOCH2_SURVIVORS = 3

# How many finalists Epoch 3 evaluates head-to-head on the full corpus when
# Epoch 2 couldn't separate them.
_EPOCH3_FINALISTS = 2

# Epoch-3 fires only when the Epoch-2 top-2 finalists are within this margin:
# equal correctness AND proxy within this delta. A wider gap means Epoch 2
# already identified the winner and Epoch 3 would be pure confirmation cost.
_TIEBREAKER_PROXY_EPS = 1.0


def _fidelity_schedule(corpus_size: int, *, n_epochs: int = 3) -> tuple[int, ...]:
    """Evenly-spaced corpus-prefix sizes for the multi-fidelity epochs.

    For a 15-conflict corpus and 3 epochs: ``(5, 10, 15)`` — Epoch 1 screens
    cheaply on a third of the corpus, Epoch 2 refines on two-thirds, Epoch 3
    validates finalists on the full corpus. The last epoch is always the full
    corpus so the final adoption decision reflects full-corpus quality.

    Small corpora are floored at their full size (no artificial subsampling
    below ~3 conflicts — a 1-2 conflict "epoch" is pure noise): a 2-conflict
    corpus yields ``(2, 2, 2)`` (all epochs full). A 3-conflict corpus yields
    ``(1, 2, 3)``.
    """
    if corpus_size <= 0:
        return ()
    # For tiny corpora, just repeat the full size — multi-fidelity only helps
    # when there's room to subsample meaningfully.
    if corpus_size < n_epochs:
        return tuple(corpus_size for _ in range(n_epochs))
    # Evenly-spaced fractions: i/n_epochs of the corpus, rounded, floored at 1.
    # The last entry is clamped to the full size (not a rounding artifact).
    sizes: list[int] = []
    for i in range(1, n_epochs + 1):
        s = max(1, round(corpus_size * i / n_epochs))
        sizes.append(min(s, corpus_size))
    sizes[-1] = corpus_size
    return tuple(sizes)


@dataclass
class _EpochTracker:
    """Tracks per-point scores across epochs for anytime best-so-far selection.

    Scores are keyed by ``(config_id, epoch)`` because the SAME configuration
    may be re-evaluated at different fidelities (a survivor from Epoch 1 is
    re-scored in Epoch 2 on a larger corpus). All comparisons are WITHIN a
    single epoch (same corpus size → same ``n_correct`` denominator); cross-
    epoch comparison is invalid because ``_compare_quality`` uses absolute
    counts. The ``best_so_far`` property sidesteps this by always returning the
    best point from the HIGHEST epoch that has any data (highest fidelity wins).
    """

    scores: dict[tuple[str, int], Any] = field(default_factory=dict)
    points_by_id: dict[str, Any] = field(default_factory=dict)
    _max_epoch: int = 0

    def record(self, point, score, *, epoch: int) -> None:
        """Record a point's score at a given epoch (fidelity level)."""
        self.scores[(point.config_id, epoch)] = score
        self.points_by_id[point.config_id] = point
        if epoch > self._max_epoch:
            self._max_epoch = epoch

    def best_in_epoch(self, epoch: int):
        """Return (best point, its score) in a single epoch, or None if empty.

        "Best" is by ``_compare_quality`` (correctness → proxy, no latency).
        Ties pick the first-recorded (deterministic)."""
        entries = [
            (pid, self.scores[(pid, epoch)])
            for pid in self.points_by_id
            if (pid, epoch) in self.scores
        ]
        if not entries:
            return None
        best_pid, best_score = entries[0]
        for pid, score in entries[1:]:
            if _compare_quality(score, best_score) > 0:
                best_pid, best_score = pid, score
        return self.points_by_id[best_pid], best_score

    @property
    def best_so_far(self):
        """The best point from the highest epoch that has any completed scores.

        Highest-fidelity epoch wins because cross-epoch comparison is invalid
        (different corpus sizes). Returns None when nothing has been recorded."""
        for epoch in range(self._max_epoch, 0, -1):
            best = self.best_in_epoch(epoch)
            if best is not None:
                return best
        return None

    def top_k(self, k: int, *, epoch: int):
        """Return the top-k (point, score) pairs in an epoch, best-first."""
        entries = [
            (self.points_by_id[pid], self.scores[(pid, epoch)])
            for pid in self.points_by_id
            if (pid, epoch) in self.scores
        ]
        # Sort by _compare_quality descending (a > b → a first). Stable on ties.
        for i in range(1, len(entries)):
            j = i
            while j > 0 and _compare_quality(entries[j][1], entries[j - 1][1]) > 0:
                entries[j], entries[j - 1] = entries[j - 1], entries[j]
                j -= 1
        return entries[:k]


def _decode_point(point) -> tuple[dict, "PromptProfile"]:
    """Decode a DesignPoint's levels into (MechanismChoices kwargs, PromptProfile).

    Extracted from the inline Phase-2 decode so any epoch's winning point can
    be decoded uniformly. Only profile-persisted knobs are extracted (mech
    fields → MechanismChoices kwargs; prompt axes → PromptProfile). Factors not
    present in the point's levels fall back to the base configuration — the
    caller's base mechanism seed for the mech fields, DEFAULT_PROFILE for the
    prompt axes — which the decoded point's own axes then update.
    """
    from capybase.prompt_profile import PromptProfile

    levels = point.levels
    # RR61-08: the SAME table the apply-side rides (DEFAULT_PROFILE
    # is PromptProfile() — the fallbacks coincide by construction,
    # verified when the table landed).
    cfg_kwargs, profile_levels = _encode_factor_levels(levels)
    profile = PromptProfile(**profile_levels)
    return cfg_kwargs, profile


def probe_two_phase(
    client: Any,
    model_cfg: ModelConfig,
    *,
    n_reps: int = 1,
    run_phase2: bool = True,
    capabilities: "ModelCapability | None" = None,
    force_factors: tuple[str, ...] = (),
    existing_choices: "MechanismChoices | None" = None,
    existing_profile: "PromptProfile | None" = None,
) -> tuple[ProbeResult, "MechanismChoices", "PromptProfile"]:
    """Multi-fidelity epoch calibration: screen, refine, tie-break — anytime.

    A sequence of cheap-to-deep epochs, each a valid stopping point:

    - **Epoch 1 (screening)**: the Resolution-IV fractional-factorial design
      samples all factor variations on a SMALL corpus prefix. Main effects +
      t-stats rank which dimensions drive performance. The epoch-1 best point is
      a usable (if rough) profile — the first "anytime" output.
    - **Epoch 2 (refinement)**: a full 2^k factorial on the top-3 factors (de-
      aliases their interactions) PLUS the top-3 epoch-1 survivors (re-evaluated
      at higher fidelity), on a LARGER corpus prefix. Discovers configurations
      the screening couldn't represent.
    - **Epoch 3 (tie-breaker)**: the top-2 epoch-2 finalists on the FULL corpus.
      Runs ONLY when epoch 2 couldn't separate them (within ``_TIEBREAKER_PROXY_EPS``).

    **Anytime halt**: at any point after the first completed eval, the caller
    can interrupt (Ctrl-C → ``KeyboardInterrupt``). The probe catches it,
    finalizes from the highest-fidelity epoch's best point, and returns normally
    so the CLI persists the best-so-far profile. A completed run is unaffected.

    Multi-fidelity: ``_compare_quality`` uses absolute ``n_correct``, so cross-
    corpus-size comparison is invalid. The ``_EpochTracker`` therefore compares
    only WITHIN an epoch (same denominator) and selects best-so-far from the
    highest epoch reached (highest fidelity wins).

    Below ``_MIN_CORPUS_FOR_MECHANISM_SELECTION`` the probe refuses and returns
    the existing choices/profile (or defaults), preserving a hand-tuned config
    through a calibrate on a small corpus.

    ``run_phase2=False`` runs only Epoch 1 (screening) and reports the factor
    ranking without adopting — useful on slow models to read which dimensions
    matter before paying for refinement (same semantics as the old ``--calibrate-
    phase1-only``).
    """
    from capybase.calibration_corpus import conflicts_with_context
    from capybase.calibration_design import (
        DesignPoint, fractional_factorial_2k, rank_factors,
    )
    from capybase.prompt_profile import DEFAULT_PROFILE, PromptProfile, set_active_profile
    from capybase.quality import (
        evaluate_setting_replicated, is_majority_correct)

    decisions: list[str] = []
    choices = MechanismChoices()
    # s27-90: a new calibration is independent — it decides fresh from the
    # TOML-known-good baseline; the stored profile it replaces is history.
    winner_profile = DEFAULT_PROFILE

    # s27-82: the guard must test the corpus the mechanism A/B actually
    # RUNS (the task-filtered one, computed below) — the old check tested
    # the always-15 default corpus, so --task config_merge ran a full
    _task_corpus = conflicts_with_context()
    if len(_task_corpus) < _MIN_CORPUS_FOR_MECHANISM_SELECTION:
        n = len(_task_corpus)
        # RR35-02: the text names what was ACTUALLY kept — the old
        # unconditional "keeping existing config" was false in both
        # directions when no producer fed the seam (defaults shipped
        # under a preservation claim).
        if existing_choices is not None or existing_profile is not None:
            kept = "keeping existing config"
        else:
            kept = "no stored config to keep — base config recorded"
        decisions.append(
            f"corpus too small for two-phase selection ({n} < "
            f"{_MIN_CORPUS_FOR_MECHANISM_SELECTION} min); {kept}"
        )
        # s27-90: the guard PRESERVES the stored mechanism config (never a
        # fresh samples=1 decision — that would silently downgrade); with
        # nothing stored it records the BASE config for the same reason:
        # the saved profile is applied OVER the TOML at run time, so a
        # default-seeded keep would replace a tuned configuration.
        preserved_choices = existing_choices if existing_choices is not None \
            else MechanismChoices(**_base_mechanism_kwargs(model_cfg))
        preserved_profile = existing_profile if existing_profile is not None \
            else winner_profile
        return (
            ProbeResult("two_phase", ok=False, detail="; ".join(decisions)),
            preserved_choices, preserved_profile,
        )

    factors = _two_phase_factors(model_cfg, capabilities=capabilities,
                                 force_factors=force_factors)

    full_corpus = conflicts_with_context()
    schedule = _fidelity_schedule(len(full_corpus))
    n_epochs = len(schedule)

    def _corpus_for(epoch: int):  # epoch is 1-based
        k = schedule[min(epoch - 1, n_epochs - 1)] if schedule else len(full_corpus)
        return full_corpus[:k]

    def _eval_point(point, *, epoch: int) -> Any:
        cfg, _prof = _apply_design_point(model_cfg, point)
        subset = _corpus_for(epoch)

        def resolve_one(conflict, context, c):
            w, lat = _resolve_under_config(client, c, conflict, context)
            if w is None:
                raise RuntimeError("no candidate produced")
            return w, None, lat

        return evaluate_setting_replicated(resolve_one, cfg, n_reps=n_reps, corpus=subset)

    tracker = _EpochTracker()
    ranking: list = []
    interrupted = False
    last_epoch_completed = 0

    try:
        # --- Epoch 1: screening on a small corpus prefix ---
        p1_design = fractional_factorial_2k(factors)
        k1 = len(_corpus_for(1))
        _progress(f"calibrate: Epoch 1/{n_epochs} screening ({len(factors)} factors, "
                  f"{len(p1_design)} points, {k1} conflicts"
                  f"{f', {n_reps} reps/point' if n_reps > 1 else ''})...")
        for i, point in enumerate(p1_design):
            _progress(f"calibrate: Epoch 1 point {i+1}/{len(p1_design)} "
                      f"({point.tag() or 'baseline'})...")
            score = _eval_point(point, epoch=1)
            tracker.record(point, score, epoch=1)
            _progress(f"calibrate:   -> {score.n_correct}/{score.total} correct")
        last_epoch_completed = 1
        # Score for effect estimation: correctness fraction (robust to corpus size).
        p1_scores = [tracker.scores[(p.config_id, 1)] for p in p1_design]
        p1_correct = [s.n_correct / max(1, s.total) for s in p1_scores]
        ranking = rank_factors(p1_correct, p1_design, factors)
        rank_summary = "; ".join(
            f"{r.name}({r.direction},|t|={abs(r.tstat):.1f})" for r in ranking[:4]
        )
        decisions.append(f"Phase 1 ranking: {rank_summary}")
        _progress(f"calibrate: Epoch 1 done — top factors: {rank_summary}")

        if run_phase2 and ranking:
            # --- Epoch 2: factorial refinement + survivors on a larger prefix ---
            top_factors = ranking[:3]
            factor_by_name = {f.name: f for f in factors}
            p2_factors = [factor_by_name[r.name] for r in top_factors if r.name in factor_by_name]
            if p2_factors:
                # The existing config's level for every factor — refinement points
                # inherit these for their non-top factors so each point is a complete
                # config. Makes the existing-baseline comparison apples-to-apples.
                existing_levels = {f.name: f.low for f in factors}

                def _merge_point(top_levels: dict, *, cid: str = "p2") -> DesignPoint:
                    merged = dict(existing_levels)
                    merged.update(top_levels)
                    return DesignPoint(config_id=cid, levels=merged)

                # Factorial on the top-3 factors (de-aliases their interactions).
                factorial_points: list[DesignPoint] = []
                for combo in itertools.product((-1, 1), repeat=len(p2_factors)):
                    top_levels = {
                        factor.name: factor.high if combo[j] > 0 else factor.low
                        for j, factor in enumerate(p2_factors)
                    }
                    factorial_points.append(_merge_point(top_levels, cid=f"e2-f{len(factorial_points)+1}"))

                # Survivors carried forward from Epoch 1 (re-evaluated at higher
                # fidelity). Ordered best-first so a mid-epoch interrupt retains
                # the most promising points. Deduped against the factorial set
                # (same levels → skip the re-eval).
                survivors = tracker.top_k(_EPOCH2_SURVIVORS, epoch=1)
                survivor_points: list[DesignPoint] = []
                seen_levels = {tuple(sorted(p.levels.items(), key=lambda kv: kv[0]))
                               for p in factorial_points}
                for spt, _sscore in survivors:
                    key = tuple(sorted(spt.levels.items(), key=lambda kv: kv[0]))
                    if key not in seen_levels:
                        survivor_points.append(DesignPoint(
                            config_id=f"e2-s{spt.config_id}", levels=dict(spt.levels),
                        ))
                        seen_levels.add(key)

                e2_pool = survivor_points + factorial_points
                k2 = len(_corpus_for(2))
                _progress(f"calibrate: Epoch 2/{n_epochs} refinement "
                          f"({len(e2_pool)} points: {len(survivor_points)} survivors + "
                          f"{len(factorial_points)} factorial, {k2} conflicts)...")
                for j, point in enumerate(e2_pool):
                    _progress(f"calibrate: Epoch 2 point {j+1}/{len(e2_pool)} "
                              f"({point.tag() or 'baseline'})...")
                    score = _eval_point(point, epoch=2)
                    tracker.record(point, score, epoch=2)
                    _progress(f"calibrate:   -> {score.n_correct}/{score.total} correct")
                last_epoch_completed = 2
                _progress(f"calibrate: Epoch 2 done")

                # --- Epoch 3: tie-breaker (only if epoch 2 top-2 are close) ---
                finalists = tracker.top_k(_EPOCH3_FINALISTS, epoch=2)
                if len(finalists) >= 2:
                    _s1, sc1 = finalists[0]
                    _s2, sc2 = finalists[1]
                    close = (
                        sc1.n_correct == sc2.n_correct
                        and abs(sc1.proxy_sum - sc2.proxy_sum) <= _TIEBREAKER_PROXY_EPS
                    )
                    if close and n_epochs >= 3:
                        k3 = len(_corpus_for(3))
                        e3_points = [
                            DesignPoint(config_id=f"e3-{fpt.config_id}",
                                        levels=dict(fpt.levels))
                            for fpt, _ in finalists
                        ]
                        _progress(f"calibrate: Epoch 3/{n_epochs} tie-breaker "
                                  f"({len(e3_points)} finalists, {k3} conflicts)...")
                        for j, point in enumerate(e3_points):
                            _progress(f"calibrate: Epoch 3 point {j+1}/{len(e3_points)} "
                                      f"({point.tag() or 'baseline'})...")
                            score = _eval_point(point, epoch=3)
                            tracker.record(point, score, epoch=3)
                            _progress(f"calibrate:   -> {score.n_correct}/{score.total} correct")
                        last_epoch_completed = 3
                        _progress(f"calibrate: Epoch 3 done")
                    elif close:
                        _progress("calibrate: top-2 close but no Epoch 3 in schedule; "
                                  "keeping Epoch 2 winner")
    except KeyboardInterrupt:
        interrupted = True
        _progress(f"calibrate: interrupted after epoch {last_epoch_completed} "
                  f"— using best-so-far")

    # --- Finalize: adopt best-so-far if it beats the existing baseline ---
    best = tracker.best_so_far
    # The seed is the BASE config's mechanism fields — the baseline the
    # probe measured ("decides fresh from the TOML-known-good
    # baseline"), not fresh defaults. Only an ADOPTED point rewrites
    # these; every keep path (tie, baseline wins, phase-1 only,
    # interrupt) records the seed into the profile, and apply_profile
    # overlays every knob onto the TOML at run time — a default-seeded
    # profile silently downgraded a tuned config (samples=3 read back
    # as 1, two_pass=true as false) on exactly the runs that decided
    # nothing. (The seed itself is _base_mechanism_kwargs — shared with
    # the early-exit's initialization, the one branch that skips this
    # probe entirely.)
    best_cfg_kwargs = _base_mechanism_kwargs(model_cfg)
    best_profile = winner_profile

    if best is not None and run_phase2:
        best_point, best_score = best

        if interrupted:
            # FAST FINALIZE: on interrupt, skip the baseline re-eval entirely.
            # The baseline comparison is a corpus sweep that can take as long as
            # a full epoch on a slow model — exactly the wrong thing to do when
            # the user just said "stop". Adopt best-so-far directly when it has
            # positive correctness (it resolved SOMETHING during the epoch); keep
            # existing when nothing scored. This makes the anytime halt truly
            # prompt: finalize in milliseconds, not minutes.
            # s27-82: adopt only on MAJORITY correctness — the old rule
            # (n_correct > 0) let a 1-of-5 design point replace the existing
            # config, which may be far better.
            if is_majority_correct(best_score.n_correct, best_score.total):
                decoded_kwargs, best_profile = _decode_point(best_point)
                best_cfg_kwargs.update(decoded_kwargs)
                decisions.append(
                    f"adopted best-so-far {best_point.config_id} "
                    f"({best_score.n_correct}/{best_score.total} correct) "
                    f"on interrupt (no baseline re-eval)"
                )
            else:
                decisions.append(
                    f"keeping existing on interrupt (best-so-far "
                    f"{best_score.n_correct}/{best_score.total} is not "
                    f"majority-correct)"
                )
        else:
            # Completed run: evaluate the existing baseline at the SAME fidelity
            # (corpus size) as the best-so-far so the adoption comparison is valid
            # (same n_correct denominator). ``best_score.total`` is the corpus size
            # at the winning epoch — slice the full corpus to match.
            existing_point = DesignPoint(
                config_id="existing",
                levels={f.name: f.low for f in factors},
            )
            existing_subset = full_corpus[:best_score.total]
            _apply_design_point(model_cfg, existing_point)

            def _resolve_existing(conflict, context, c):
                w, lat = _resolve_under_config(client, c, conflict, context)
                if w is None:
                    raise RuntimeError("no candidate produced")
                return w, None, lat

            # The baseline eval is itself a corpus sweep — protect it from a
            # failure. When the baseline can't be scored, adopt best-so-far ONLY
            # if it showed positive correctness.
            try:
                existing_score = evaluate_setting_replicated(
                    _resolve_existing, model_cfg, n_reps=n_reps, corpus=existing_subset,
                )
                baseline_available = True
            except KeyboardInterrupt:
                # s27-82: a Ctrl-C landing HERE (the baseline sweep is a
                # full-corpus eval) used to propagate out of run_calibration —
                # no profile written, the entire probe lost. s27-84: degrade
                # to the SAME majority-correct fast-finalize policy as an
                # epoch interrupt (the old fall-through adopted on
                # n_correct > 0 via the baseline-unavailable arm).
                interrupted = True
                baseline_available = False
                decisions.append(
                    "baseline re-eval interrupted — fast-finalize policy"
                )
                if is_majority_correct(best_score.n_correct,
                                       best_score.total):
                    decoded_kwargs, best_profile = _decode_point(best_point)
                    best_cfg_kwargs.update(decoded_kwargs)
                    decisions.append(
                        f"adopted best-so-far {best_point.config_id} "
                        f"({best_score.n_correct}/{best_score.total} correct)")
                else:
                    decisions.append(
                        f"keeping existing (best-so-far "
                        f"{best_score.n_correct}/{best_score.total} is not "
                        f"majority-correct)")
            except Exception as exc:  # noqa: BLE001 - never crash on finalize
                baseline_available = False
                decisions.append(f"baseline eval failed ({exc}); adopting best-so-far")

            if baseline_available:
                # Adopt ONLY on a strict improvement (correctness → proxy, no
                # latency). A tie keeps existing — the conservative principle.
                if _compare_quality(best_score, existing_score) > 0:
                    decoded_kwargs, best_profile = _decode_point(best_point)
                    best_cfg_kwargs.update(decoded_kwargs)
                    decisions.append(
                        f"Epoch {last_epoch_completed} winner: {best_point.config_id} "
                        f"({best_score.n_correct}/{best_score.total} correct"
                        f"{f', {n_reps} reps' if n_reps > 1 else ''})"
                    )
                else:
                    cmp = _compare_quality(best_score, existing_score)
                    if cmp == 0:
                        decisions.append(
                            f"best-so-far ties existing ({existing_score.n_correct}/"
                            f"{existing_score.total} correct); keeping existing"
                        )
                    else:
                        decisions.append(
                            f"existing beats best-so-far ({existing_score.n_correct}/"
                            f"{existing_score.total} correct); keeping it"
                        )
            elif not interrupted:
                # Baseline unavailable (eval-failure path): adopt best-so-far
                # iff it has positive correctness; else keep existing.
                # s27-85: `not interrupted` — an interrupt-during-baseline
                # already decided via the majority rule above; falling
                # through here re-adopted on n_correct > 0 (the s27-84
                # unification was stillborn).
                if best_score.n_correct > 0:
                    decoded_kwargs, best_profile = _decode_point(best_point)
                    best_cfg_kwargs.update(decoded_kwargs)
                    decisions.append(
                        f"adopted best-so-far {best_point.config_id} "
                        f"({best_score.n_correct}/{best_score.total} correct) "
                        f"without baseline comparison"
                    )
                else:
                    decisions.append(
                        "keeping existing (best-so-far has no correct resolutions "
                        "and baseline unavailable)"
                    )
    elif best is not None and not run_phase2:
        decisions.append("Phase 1 only (screening); keeping existing config")
    elif interrupted:
        decisions.append("interrupted before any epoch completed; keeping existing config")

    if interrupted:
        decisions.append(
            f"INTERRUPTED after epoch {last_epoch_completed} "
            f"(profile reflects best-so-far, may be less refined)"
        )

    choices = MechanismChoices(**best_cfg_kwargs)
    set_active_profile(best_profile if best_profile != DEFAULT_PROFILE else None)
    ok = (
        choices.samples > 1
        or any(getattr(choices, f) for f, _ in _CANDIDATE_MECHANISMS)
        or best_profile != DEFAULT_PROFILE
    )
    return (
        ProbeResult("two_phase", ok=ok, detail="; ".join(decisions)),
        choices, best_profile,
    )


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def _progress(msg: str) -> None:
    """Print a calibration progress line to stderr, flushed immediately.

    The calibration report is buffered to stdout and printed only at the end,
    which makes a multi-hour corpus sweep on a slow model a black box. This
    emits phase markers to stderr (so it interleaves correctly when stdout is
    redirected to a file) with flush=True so each line appears live. Disabled
    when stderr isn't a tty? No — always emit: a redirected run greps the log
    for progress too. Quiet under --json is the caller's job (it suppresses
    stderr separately if needed).
    """
    import sys
    print(msg, file=sys.stderr, flush=True)


def _gen_timeout_from_latency(
    latencies_ms: list[float],
    *,
    max_tokens: int = 0,
    probed_budget: int = 0,
) -> int:
    """Derive a generation timeout (seconds) from observed latencies.

    The probe's mean latency was measured at a SMALL output budget (the smallest
    ladder rung that succeeded, ``probed_budget`` — often 1024-2048). The real
    resolve uses the calibrated ``max_tokens`` (e.g. 16384 after headroom), and a
    larger output budget takes proportionally longer to generate. So the timeout
    scales latency by ``(max_tokens / probed_budget)``, capped by
    :data:`_MAX_TOKENS_TIMEOUT_SCALE` so a huge budget doesn't produce a
    multi-hour deadline.

    Floored at :data:`_MIN_GEN_TIMEOUT` (180s) so calibration never produces a
    worse timeout than the out-of-box default, and headroom-multiplied
    (:data:`_LATENCY_HEADROOM`) for reasoning-chain variance. Returns
    :data:`_DEFAULT_GEN_TIMEOUT` when no latencies were observed.
    """
    if not latencies_ms:
        return _DEFAULT_GEN_TIMEOUT
    mean_ms = sum(latencies_ms) / len(latencies_ms)
    timeout = (mean_ms / 1000.0) * _LATENCY_HEADROOM
    # Scale by the output-budget ratio: real generations use max_tokens, the
    # probe measured latency at probed_budget. A 16384-token answer takes far
    # longer than the 2048-token probe that timed it.
    if max_tokens > 0 and probed_budget > 0 and max_tokens > probed_budget:
        scale = min(_MAX_TOKENS_TIMEOUT_SCALE, max_tokens / probed_budget)
        timeout = timeout * scale
    return max(_MIN_GEN_TIMEOUT, int(round(timeout)))


@dataclass
class CalibrationReport:
    """Full output of :func:`run_calibration`: the profile plus per-probe detail
    for the CLI's report. ``ok`` reflects whether the max_tokens
    probe succeeded — the deciding signal (RR35-11: the docstring
    said "reachability", and a reachable server whose model answers
    unparseably printed "endpoint unreachable", sending the operator
    to debug connectivity instead of the JSON contract); probes that
    couldn't be tuned are reported but never abort the run."""

    profile: ModelProfile
    results: list[ProbeResult]
    ok: bool


def run_calibration(
    client: Any,
    model_cfg: ModelConfig,
    *,
    run_mechanisms: bool = True,
    run_prompt_profile: bool = True,
    n_reps: int = 1,
    run_phase2: bool = True,
    force_factors: tuple[str, ...] = (),
    task: str | None = None,
    embeddings_model: str = "",
    embeddings_base_url: str = "",
    existing_profile: "ModelProfile | None" = None,
) -> CalibrationReport:
    """Run every probe and assemble a :class:`ModelProfile`.

    Order matters: reachability gates the rest (if the server is down, we still
    return a profile of conservative defaults and ``ok=False`` so the CLI can
    report the failure and exit non-zero without writing). max_tokens is probed
    before json_mode/logprobs/end-to-end so those probes use a tuned budget.

    The mechanism + prompt-rendering selection is now a single **two-phase
    designed experiment** (``probe_two_phase``): a Resolution-IV fractional-
    factorial screening of all factors (prompt axes + mechanism/sampling) →
    focused full-factorial refinement on the top factors. ``run_mechanisms`` /
    ``run_prompt_profile`` both gate this single probe (either False skips the
    whole sweep). Used by ``--dry-run`` so a dry run is a quick capability
    check, not a multi-hour corpus evaluation.

    ``n_reps`` is the replication count for each design point's corpus eval
    (majority vote across reps) — the noise-robustness fix for thinking models.
    Default 1 (single-pass, for fast/stable models).

    ``run_phase2=False`` runs only the Phase-1 screening and reports the factor
    ranking without committing to a Phase-2 selection (keeps existing config) —
    useful on slow models to read which dimensions matter before paying for
    refinement.

    ``model_cfg`` is the active config (its ``model``/``base_url``/``api_key``
    identify the target). The returned profile's ``model`` is taken from
    ``model_cfg`` so the runtime overlay matches by name.

    ``embeddings_model`` is the embedding model name for the ``/v1/embeddings``
    probe. On a multi-model server this is the EMBEDDING slot's id/alias (distinct
    from the completion model); passing the completion model name there yields a
    400 "model not found" and a spurious unsupported verdict. Empty = reuse the
    completion model name (single-model server that also embeds).

    ``embeddings_base_url`` is the embeddings endpoint's host, when it differs
    from the completion model's (``memory.embeddings_base_url``) — threaded to
    the probe for the same reason: the capability verdict must describe the
    endpoint the run embeds against.
    """
    results: list[ProbeResult] = []

    # Set the active task-type filter so conflicts_with_context() (called inside
    # evaluate_setting) uses the right task family's corpus. None = the default
    # merge_conflict_resolution corpus (backward compat).
    from capybase.calibration_corpus import set_active_task_type
    set_active_task_type(task)

    reach = probe_reachability(client, model_cfg)
    results.append(reach)
    if not reach.ok:
        # Server unreachable: return a default profile but flag failure so the
        # CLI doesn't persist settings it couldn't actually verify.
        # RR39-27: the note carries the probe's OWN detail — the
        # static "endpoint unreachable" string sent the operator to
        # debug the network for a healthy server whose reasoning model
        # exhausted the 16-token ping inside <think> with no visible
        # content (an empty response is a MODEL-behavior finding;
        # RR35-11 fixed the ok-signal half, the notes string
        # survived).
        _reach_note = (
            f"calibration aborted: {reach.detail or 'probe failed'}")
        profile = ModelProfile(
            model=model_cfg.model,
            max_tokens=_DEFAULT_MAX_TOKENS,
            json_mode=_DEFAULT_JSON_MODE,
            capture_token_entropy=_DEFAULT_LOGPROBS,
            generation_timeout_seconds=_DEFAULT_GEN_TIMEOUT,
            context_window=0,
            avg_latency_ms=0.0,
            probed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            capybase_version=getattr(capybase, "__version__", ""),
            notes=[_reach_note],
        )
        return CalibrationReport(profile=profile, results=results, ok=False)

    mt_result, max_tokens, latencies, first_success = probe_max_tokens(client, model_cfg)
    results.append(mt_result)

    # Context window discovery (cheap GET to /v1/models). 0 = unknown/disabled;
    # never aborts calibration. Done early so the profile carries it.
    cw_result, context_window = probe_context_window(model_cfg)
    results.append(cw_result)

    # Use the tuned budget for the remaining probes so they reflect reality.
    tuned_cfg = model_cfg.model_copy(update={"max_tokens": max_tokens})

    jm_result = probe_json_mode(client, tuned_cfg)
    results.append(jm_result)
    lp_result = probe_logprobs(client, tuned_cfg)
    results.append(lp_result)
    # Embeddings capability: a quick one-call check, parallel to
    # the logprobs probe. When supported, the profile enables semantic RAG; the
    # BM25 retriever is the fallback otherwise. Cheap, so always run it.
    emb_result = probe_embeddings(
        tuned_cfg,
        embeddings_model=embeddings_model,
        embeddings_base_url=embeddings_base_url,
    )
    results.append(emb_result)
    # End-to-end uses the DETECTED json_mode (not the config default): if the
    # server rejects response_format, exercising it here would only re-prove
    # the failure we already recorded. The e2e probe checks parseability of a
    # real resolution under the settings we'll actually run with. The structured
    # capability probe (§5) runs alongside it: N quick calls measuring JSON
    # success rate, CoT length, and instruction-following — the signals that
    # drive adaptive factor selection (Part 1b) and the early-exit (Part 2).
    e2e_cfg = tuned_cfg.model_copy(update={"json_mode": jm_result.ok})
    e2e_result = probe_end_to_end(client, e2e_cfg)
    results.append(e2e_result)
    cap_result, capabilities = probe_capabilities_detailed(client, e2e_cfg)
    results.append(cap_result)

    # Two-phase designed calibration: a single fractional-factorial screening of
    # all factors (prompt axes + mechanism/sampling) → focused refinement on the
    # top factors. Replaces the prior independent mechanism + prompt-profile
    # A/Bs. Uses the tuned budget + detected json_mode so the eval reflects the
    # settings we'd actually run with. Degrades gracefully (any error leaves the
    # config at defaults/existing); never aborts calibration. Skipped under
    # --dry-run (run_mechanisms/run_prompt_profile both gate it). n_reps makes
    # each design point's score noise-robust (majority vote) for thinking models.
    # The capability signals adapt WHICH factors are screened (Part 1b) and can
    # short-circuit the DOE for near-perfect models (Part 2).
    mech_cfg = e2e_cfg
    # The mechanism fields start from the BASE config — the configuration the
    # probes above ran with — not fresh defaults: a keep that records defaults
    # replaces a tuned TOML at run time (the early exit below and the
    # too-small-corpus guard are the keeps that never decided).
    choices = MechanismChoices(**_base_mechanism_kwargs(model_cfg))
    existing_choices = None
    # s27-90: the DOE is INDEPENDENT of prior calibrations — baseline and
    # Phase-2 inheritance come from the TOML-known-good levels; the stored
    # profile is never seeded into the design. The stored mechanism choices
    # are carried ONLY by the too-small-corpus guard below (preserve
    # without decide).
    if existing_profile is not None and existing_profile.model == model_cfg.model:
        q = existing_profile.quality
        existing_choices = MechanismChoices(
            samples=q.samples, two_pass=q.two_pass, plan_search=q.plan_search,
            prompt_variants=q.prompt_variants, diverse_sampling=q.diverse_sampling,
            enable_self_consistency=q.enable_self_consistency,
        )

    from capybase.prompt_profile import DEFAULT_PROFILE as _DEFAULT_PROMPT

    # Early-exit (Part 2): a near-perfect model (high JSON success, follows
    # instructions, not a thinking model) doesn't need the DOE — lock in the
    # cheap baseline and skip the expensive corpus sweep. This turns a strong
    # model's calibration from hours to minutes.
    if (
        run_mechanisms and run_prompt_profile
        and capabilities.is_strong_model
        and not force_factors
    ):
        results.append(ProbeResult(
            "two_phase", ok=False,
            detail="early-exit: near-perfect on probe AND corpus spot-check "
                   f"(json_success={capabilities.json_success_rate:.0%}, "
                   f"corpus_correct={capabilities.corpus_correct_rate:.0%} "
                   f"of {capabilities.corpus_spotcheck_n} spot-check); "
                   "DOE skipped, cheap baseline locked in",
        ))
        prompt_winner = _DEFAULT_PROMPT
        _kept_on = [name for name, on in (
            ("two_pass", choices.two_pass),
            ("plan_search", choices.plan_search),
            ("prompt_variants", choices.prompt_variants),
            ("diverse_sampling", choices.diverse_sampling),
            ("self_consistency", choices.enable_self_consistency),
        ) if on]
        mech_result = ProbeResult(
            "mechanisms", ok=False,
            detail="skipped (early-exit: near-perfect model); base config "
                   f"recorded (samples={choices.samples}, mechanisms "
                   f"{'/'.join(_kept_on) or 'all off'})",
        )
        results.append(mech_result)
        pp_result = ProbeResult(
            "prompt_profile", ok=(prompt_winner != _DEFAULT_PROMPT),
            detail=f"skipped (early-exit); layout={prompt_winner.output_layout.value}",
        )
        results.append(pp_result)
    elif run_mechanisms and run_prompt_profile:
        tp_result, choices, prompt_winner = probe_two_phase(
            client, mech_cfg,
            existing_choices=existing_choices,
            # RR35-02: the guard's preserve branch covers the PROMPT
            # too — the seam existed but the forwarding leg did not.
            existing_profile=(
                # RR61-07's wave: UNWRAP the section — the param is a
                # PromptProfile and the guard path RETURNS it as
                # prompt_winner (the near-crash: the section reached
                # the pp_result construction and raised on
                # .output_layout one line before the note dispatch).
                existing_profile.prompt.profile
                if existing_profile is not None and model_cfg is not None
                and existing_profile.model == model_cfg.model
                else None),
            n_reps=n_reps, run_phase2=run_phase2,
            capabilities=capabilities, force_factors=force_factors,
        )
        results.append(tp_result)
        mech_result = ProbeResult(
            "mechanisms", ok=(
                choices.samples > 1 or any(
                    getattr(choices, f) for f, _ in _CANDIDATE_MECHANISMS
                )
            ),
            # RR61-07: the too-small guard's refusal RIDES the detail —
            # the old synthesis replaced it with the preserved choices'
            # shape ("samples=1, all mechanisms off"), so the notes
            # dispatch could not tell a refusal from a run-and-lose and
            # asserted a baseline comparison that never ran.
            detail=(
                (tp_result.detail + "; ")
                if "corpus too small" in (tp_result.detail or "")
                else ""
            ) + f"samples={choices.samples}, "
                f"{', '.join(f for f in ('two_pass','plan_search','prompt_variants','diverse_sampling','enable_self_consistency') if getattr(choices, f)) or 'all mechanisms off'}",
        )
        results.append(mech_result)
        pp_result = ProbeResult(
            "prompt_profile",
            ok=(prompt_winner != _DEFAULT_PROMPT),
            detail=f"layout={prompt_winner.output_layout.value}, position={prompt_winner.instruction_position.value}",
        )
        results.append(pp_result)
    else:
        # s27-90: independence — an elided sweep means NO mechanism decision
        # was made; the profile records the base configuration it ran with
        # (never written under --dry-run / phase-1-only, but the report text
        # is).
        prompt_winner = _DEFAULT_PROMPT
        _elided_on = [name for name, on in (
            ("two_pass", choices.two_pass),
            ("plan_search", choices.plan_search),
            ("prompt_variants", choices.prompt_variants),
            ("diverse_sampling", choices.diverse_sampling),
            ("self_consistency", choices.enable_self_consistency),
        ) if on]
        mech_result = ProbeResult(
            "mechanisms", ok=False,
            detail="skipped (sweep elided); base config recorded "
                   f"(samples={choices.samples}, mechanisms "
                   f"{'/'.join(_elided_on) or 'all off'})",
        )
        results.append(mech_result)
        pp_result = ProbeResult(
            "prompt_profile", ok=False,
            detail="skipped (--dry-run: prompt-rendering sweep elided)",
        )
        results.append(pp_result)

    # RR39-38: the host-free-profile wall at the NOTES INTAKE — a
    # probe failure whose exception text names the host (a provider
    # base_url missing its scheme raises "unknown url type:
    # sched-lab01.local") used to write the machine name into the
    # persisted ModelProfile the AGENTS.md documents as host-free and
    # shareable (and, if the user's provider file lived in-repo, the
    # pre-commit endpoint guard would then trip on a commit that has
    # nothing to do with endpoints). The pre-commit guard's OWN
    # classes, scrubbed to a placeholder (RR39-38's review pass):
    # non-loopback IPv4 literals, *.local hostnames, url-shaped text,
    # DESKTOP-* machine names, and the guard's host/provider name
    # family — a typo'd scheme (a bare host:port with no scheme
    # raises "unknown url type") rode the note verbatim. The family
    # literal below is the guard's OWN vocabulary, mirrored under its
    # allow marker.
    import re as _re_scrub

    _HOST_SHAPE_RE = _re_scrub.compile(
        r"(?i:\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?)"
        r"|(?i:[\w.-]+\.local(?::\d{1,5})?)"
        r"|(?i:[a-z][a-z0-9+.-]*://[^\s,;\"')]+)"
        r"|(?i:\bnova(?:[-_][\w-]*|\b))"  # endpoint-guard: allow
        r"|\bDESKTOP-[A-Z0-9-]+")

    def _host_free(t: str) -> str:
        return _HOST_SHAPE_RE.sub("<endpoint>", t)

    def _note(t: str) -> None:
        notes.append(_host_free(t))

    notes: list[str] = []
    if not jm_result.ok:
        _note("json_mode disabled (server rejected or mishandled response_format)")
    if not lp_result.ok:
        _note("logprobs unavailable; capture_token_entropy off")
    if not cw_result.ok:
        _note(f"context window not discovered: {cw_result.detail}")
    else:
        _note(f"context window {context_window} tokens; prompt trimming enabled")
    if not emb_result.ok:
        _note("embeddings unavailable; RAG stays lexical (BM25)")
    else:
        _note("embeddings available; semantic RAG enabled")
    if not e2e_result.ok:
        _note(f"end-to-end check failed: {e2e_result.detail}")
    if not mech_result.ok:
        # RR35-10: the note must report what HAPPENED — the same
        # ok=False fires for a real run-and-lose, the early-exit
        # (near-perfect model, DOE skipped), and the --dry-run
        # elision; the old unconditional text asserted a baseline
        # comparison that never ran.
        if "skipped" in (mech_result.detail or ""):
            _note(
                "mechanisms skipped (%s); base config recorded"
                % mech_result.detail.split("(")[-1].split(")")[0])
        elif "corpus too small" in (mech_result.detail or ""):
            # RR61-07: the third shape — the too-small-corpus guard
            # REFUSED to run the comparison and preserved the config
            # precisely so a bigger corpus could re-enable selection;
            # the stale else text asserted a baseline comparison that
            # never ran (the note read as "the model is at its
            # ceiling" when the truth was the opposite).
            _note(
                "mechanism selection refused (corpus below the "
                f"{_MIN_CORPUS_FOR_MECHANISM_SELECTION}-conflict "
                "floor); the stored or base config recorded — a larger "
                "corpus re-enables selection")
        else:
            _note("no mechanism beat the single-sample "
                  "baseline; all left off")

    avg_ms = sum(latencies) / len(latencies) if latencies else 0.0
    from capybase.calibration_profile import PromptProfileSection
    profile = ModelProfile(
        model=model_cfg.model,
        max_tokens=max_tokens,
        json_mode=jm_result.ok,
        capture_token_entropy=lp_result.ok,
        generation_timeout_seconds=_gen_timeout_from_latency(
            latencies, max_tokens=max_tokens, probed_budget=first_success,
        ),
        context_window=context_window,
        samples=choices.samples,
        two_pass=choices.two_pass,
        plan_search=choices.plan_search,
        prompt_variants=choices.prompt_variants,
        diverse_sampling=choices.diverse_sampling,
        enable_self_consistency=choices.enable_self_consistency,
        enable_embedding_rag=emb_result.ok,
        prompt=PromptProfileSection(profile=prompt_winner),
        avg_latency_ms=round(avg_ms, 1),
        probed_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
        capybase_version=getattr(capybase, "__version__", ""),
        notes=notes,
    )
    # ``ok`` requires the core knobs to actually have been tuned: max_tokens
    # must have succeeded (reachability already passed). Capability/mechanism
    # probes that come back unsupported are legitimate findings, not failures.
    ok = mt_result.ok
    return CalibrationReport(profile=profile, results=results, ok=ok)
