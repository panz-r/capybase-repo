"""Decisions adapter: bounded, typed questions to a decision endpoint.

The Decisions capability (M15-1; absorbs S30-196 T2) lets Capybase ask
CHEAP structured questions — a hundred decision queries cost less than
one generative prompt — while the generative model keeps every task
that produces or edits code. The first (and currently only) endpoint
speaking the contract is SystemOne, an OpenAI-compatible decision
service mounted at ``<base>/systemone`` on the provider's /v1 root.

THE LAW (S30-9/M15, load-bearing): decisions make Capybase BETTER
INFORMED, never more authoritative. Everything here returns provisional
evidence — a choice among OFFERED options with optional
probabilities/confidence — and nothing here can authorize a transport,
satisfy an obligation, expand an editable region, or bypass a gate.
Confidence is never authority.

Design contract (the fail-open rule):

- :meth:`SystemOneClient.ask` NEVER raises. Transport faults, server
  errors, malformed answers, and locally-refused questions all return a
  :class:`DecisionOutcome` with ``ok=False`` and an error class. A run
  without decisions must behave exactly like a run where every decision
  failed — decisions degrade to "uninformed", never to "broken".
- Candidates and options originate from Capybase (repo-derived); the
  endpoint CHOOSES among them, it never invents symbols (an answer
  naming an unoffered option is rejected with ``choice_out_of_options``).
- Questions are bounded BEFORE the wire (packet chars, option count,
  context items) — the local guard declines oversized questions so a
  budget overrun is a cheap local error, not a server 400.

Question versioning: every question carries ``version="dq-1"``. M15-2
extends the packet vocabulary (COMPONENT claims, competing hypotheses);
the version string is the wire-compatibility key, and a server that
does not know a version is expected to say so (surfaced verbatim as the
error class ``server_rejected_version`` when detectable).

This module is transport-complete but CALLER-FREE by design: no
orchestrator site asks a question yet (M15-2..M15-8 add the seats, and
until then the capability is configured-but-idle — readiness is never
promoted to requirement before M15-10).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from capybase.config import SystemOneConfig

#: The wire path appended to the provider's /v1 root.
SYSTEMONE_PATH = "/systemone"

#: Sentinel option offered when a question admits "none of these" — the
#: M15-2 rule that NONE is an answer, not insufficient evidence.
NONE_OF_THE_ABOVE = "NONE_OF_THE_ABOVE"

#: Packet version for the v1 question vocabulary (single-choice).
QUESTION_VERSION = "dq-1"

#: Default local bounds (chars are packet-wide: question + options +
#: context + JSON overhead — the input limit includes question overhead).
DEFAULT_MAX_PACKET_CHARS = 6000
DEFAULT_MAX_OPTIONS = 16
DEFAULT_MAX_CONTEXT_ITEMS = 12

# Error classes (stable strings; the journal and tests pin these).
ERR_NOT_READY = "not_configured"
ERR_KIND_UNSUPPORTED = "kind_unsupported_v1"
ERR_EMPTY_OPTIONS = "empty_options"
ERR_TOO_MANY_OPTIONS = "too_many_options"
ERR_TOO_MUCH_CONTEXT = "too_many_context_items"
ERR_PACKET_TOO_LARGE = "packet_exceeds_local_budget"
ERR_TRANSPORT = "transport_error"
ERR_HTTP_STATUS = "http_status"
ERR_MALFORMED_ANSWER = "malformed_answer"
ERR_CHOICE_OUT_OF_OPTIONS = "choice_out_of_options"


class TransportError(RuntimeError):
    """One transport attempt failed (connection, timeout, 5xx)."""


#: Injectable transport: one attempt. Returns parsed JSON. Raises
#: TransportError on connection/timeout/5xx faults; a non-2xx client
#: error (4xx) raises TransportError carrying the status so the caller
#: can classify permanent vs transient.
Transport = Callable[[str, bytes, Mapping[str, str], float], dict]


def stdlib_transport(url: str, body: bytes, headers: Mapping[str, str],
                     timeout: float) -> dict:
    """Default pure-stdlib transport (one attempt, no retries)."""
    req = urllib.request.Request(url, data=body, headers=dict(headers),
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise TransportError(f"http_{exc.code}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise TransportError(f"connection: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise TransportError(f"non-json response: {exc}") from exc


@dataclass
class DecisionQuestion:
    """One bounded, versioned question. v1: kind=choice only."""

    text: str
    options: list[str]
    context: list[str] = field(default_factory=list)
    allow_none: bool = True
    kind: str = "choice"
    version: str = QUESTION_VERSION

    def allowed_answers(self) -> set[str]:
        s = set(self.options)
        if self.allow_none:
            s.add(NONE_OF_THE_ABOVE)
        return s

    def packet_chars(self) -> int:
        """Size of the wire body — the budget unit (overhead included)."""
        return len(json.dumps(self.to_body(model="")))

    def to_body(self, *, model: str) -> dict[str, Any]:
        return {
            "model": model,
            "version": self.version,
            "kind": self.kind,
            "question": self.text,
            "options": list(self.options),
            "context": list(self.context),
            "none_option": self.allow_none,
        }


@dataclass
class DecisionAnswer:
    """The endpoint's answer — carried verbatim, membership-validated."""

    choice: str
    probabilities: dict[str, float] | None = None
    confidence: float | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass
class DecisionOutcome:
    """Fail-open result: ``ok`` or an error class — never an exception."""

    ok: bool = False
    answer: DecisionAnswer | None = None
    error: str | None = None
    error_detail: str | None = None
    latency_ms: float = 0.0
    attempts: int = 0
    question: DecisionQuestion | None = None


def _parse_answer(payload: Any,
                  allowed: set[str]) -> tuple[DecisionAnswer | None,
                                              str | None, str | None]:
    """Validate + carry an answer. Returns (answer, error, detail)."""
    if not isinstance(payload, dict):
        return None, ERR_MALFORMED_ANSWER, "response is not an object"
    choice = payload.get("choice")
    if not isinstance(choice, str) or not choice:
        return None, ERR_MALFORMED_ANSWER, "missing or non-string choice"
    if choice not in allowed:
        return None, ERR_CHOICE_OUT_OF_OPTIONS, choice
    probabilities: dict[str, float] | None = None
    raw_p = payload.get("probabilities")
    if isinstance(raw_p, dict):
        try:
            probabilities = {str(k): float(v) for k, v in raw_p.items()}
        except (TypeError, ValueError):
            probabilities = None  # verbatim copy stays in .raw
    confidence: float | None = None
    raw_c = payload.get("confidence")
    if isinstance(raw_c, (int, float)):
        confidence = float(raw_c)
    return DecisionAnswer(choice=choice, probabilities=probabilities,
                          confidence=confidence, raw=dict(payload)), None, None


class SystemOneClient:
    """The decision endpoint client. ``ask()`` never raises (fail-open)."""

    def __init__(self, config: SystemOneConfig,
                 transport: Transport = stdlib_transport) -> None:
        self.config = config
        self._transport = transport
        #: Optional telemetry hook — ``fn(event: str, detail: dict)``
        #: called on every terminal outcome (M15-8 wires this to the
        #: journal; until then callers may pass a plain logger).
        self.on_event: Callable[[str, dict], None] | None = None

    # --- readiness ---------------------------------------------------
    @property
    def ready(self) -> bool:
        """Configured-and-pointed — the readiness check (absent = off)."""
        return bool(self.config.base_url and self.config.model)

    def endpoint(self) -> str:
        """``<base>/systemone`` — appended to the /v1 root, never replacing."""
        return self.config.base_url.rstrip("/") + SYSTEMONE_PATH

    # --- the one public call ------------------------------------------
    def ask(self, question: DecisionQuestion) -> DecisionOutcome:
        started = time.monotonic()
        outcome = self._ask(question)
        outcome.latency_ms = round(
            (time.monotonic() - started) * 1000.0, 1)
        if self.on_event is not None:
            self.on_event(
                "decision_outcome",
                {"ok": outcome.ok, "error": outcome.error,
                 "latency_ms": outcome.latency_ms,
                 "kind": question.kind, "version": question.version},
            )
        return outcome

    # --- internals -----------------------------------------------------
    def _ask(self, question: DecisionQuestion) -> DecisionOutcome:
        if not self.ready:
            return DecisionOutcome(
                ok=False, error=ERR_NOT_READY, question=question)
        if question.kind != "choice":
            # v1 speaks choice only; M15-2 adds COMPONENT claims.
            return DecisionOutcome(
                ok=False, error=ERR_KIND_UNSUPPORTED, question=question)
        if not question.options:
            return DecisionOutcome(
                ok=False, error=ERR_EMPTY_OPTIONS, question=question)
        if len(question.options) > self.config.max_options:
            return DecisionOutcome(
                ok=False, error=ERR_TOO_MANY_OPTIONS,
                error_detail=str(len(question.options)), question=question)
        if len(question.context) > self.config.max_context_items:
            return DecisionOutcome(
                ok=False, error=ERR_TOO_MUCH_CONTEXT,
                error_detail=str(len(question.context)), question=question)
        body = json.dumps(
            question.to_body(model=self.config.model)).encode("utf-8")
        if len(body) > self.config.max_packet_chars:
            return DecisionOutcome(
                ok=False, error=ERR_PACKET_TOO_LARGE,
                error_detail=f"{len(body)}>{self.config.max_packet_chars}",
                question=question)

        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        url = self.endpoint()

        attempts = 0
        last_error: tuple[str, str] | None = None
        for _ in range(max(1, self.config.retry_attempts)):
            attempts += 1
            try:
                payload = self._transport(
                    url, body, headers, self.config.request_timeout_seconds)
            except TransportError as exc:
                last_error = (self._classify(str(exc)), str(exc))
                # A 4xx is a permanent per-request shape error (bad body,
                # unknown model) — retrying identically cannot help.
                if last_error[0].startswith(f"{ERR_HTTP_STATUS}:4"):
                    break
                continue
            answer, err, detail = _parse_answer(
                payload, question.allowed_answers())
            if err is None:
                return DecisionOutcome(
                    ok=True, answer=answer, attempts=attempts,
                    question=question)
            return DecisionOutcome(
                ok=False, error=err, error_detail=detail,
                attempts=attempts, question=question)
        return DecisionOutcome(
            ok=False, error=last_error[0] if last_error else ERR_TRANSPORT,
            error_detail=last_error[1] if last_error else None,
            attempts=attempts, question=question)

    @staticmethod
    def _classify(detail: str) -> str:
        """Transient vs permanent transport faults (4xx = permanent)."""
        if detail.startswith("http_"):
            code = detail[5:]
            if code.isdigit() and code.startswith("4"):
                return f"{ERR_HTTP_STATUS}:{code}"
            return ERR_TRANSPORT  # 5xx retried above; terminal if all failed
        return ERR_TRANSPORT
