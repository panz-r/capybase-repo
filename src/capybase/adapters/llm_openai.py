"""OpenAI-compatible LLM adapter (local llama-server, etc.).

Posts to ``{base_url}/chat/completions`` with ``response_format`` JSON mode
and parses the structured resolution. Uses only stdlib ``urllib`` so capybase
has no hard network dependency. On any HTTP/parse failure the adapter returns
a candidate with ``needs_human=True`` and a parse warning — it never raises
into the orchestrator, so a flaky model degrades to escalation, not a crash.
"""

from __future__ import annotations

import http.client
import json
import math
import logging
import random
import socket
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Protocol, TypeVar

from capybase.adapters.parsers import parse_resolution_json
from capybase.config import ModelConfig

_log = logging.getLogger("capybase.llm")

T = TypeVar("T")

# RR38-10: how long the early-stop usage drain may wait for the
# usage/[DONE] tail after a complete answer (seconds). Short by
# design — the drain is best-effort accounting, never a delay the
# fast path pays for a server that stays silent after answering.
# (Tests may override via an ``early_stop_usage_drain_seconds``
# attribute on the config object; ModelConfig keeps the default.)
_USAGE_DRAIN_SECONDS = 2.0


def _typed_usage(u: Any) -> tuple[int | None, int | None]:
    """Typed read of an OpenAI ``usage`` block: ints only, bools refused.

    ``json.loads`` admits ``NaN``/``Infinity`` literals, and a
    nonconforming server can send token counts as strings or bools —
    any of these poisons the cost ledger's sum (a NaN total never
    trips a budget comparison). Wrong-shaped values read as absent.
    """
    if not isinstance(u, dict):
        return None, None
    pt = u.get("prompt_tokens")
    ct = u.get("completion_tokens")
    return (
        pt if isinstance(pt, int) and not isinstance(pt, bool) else None,
        ct if isinstance(ct, int) and not isinstance(ct, bool) else None,
    )


def _is_retryable(exc: BaseException) -> bool:
    """Should this raised exception trigger a transport retry?

    Retryable (transient): connection errors, socket timeouts, HTTP 5xx (server
    errors / overloaded / gateway timeouts), and the adapter's own
    timed-out-read RuntimeErrors. NOT retryable: HTTP 4xx (caller errors — a
    retry fails identically), the "unexpected response shape" RuntimeError
    (malformed non-error response — not a transport fault), and the
    "exceeded hard deadline" RuntimeError (the model itself stalled for the full
    generation budget on this prompt — retrying the same prompt stalls again).
    """
    # Inspect the cause chain: the worker wraps the original network exception
    # in a RuntimeError via `raise RuntimeError(...) from got`, so the real
    # HTTPError/URLError/socket.timeout is on __cause__.
    chain: list[BaseException] = [exc]
    cause = getattr(exc, "__cause__", None)
    if cause is not None:
        chain.append(cause)

    for e in chain:
        # HTTP 5xx is retryable; HTTP 4xx is not.
        if isinstance(e, urllib.error.HTTPError):
            return e.code >= 500
        # Connection refused, DNS failure, reset, etc.
        if isinstance(e, urllib.error.URLError):
            return True
        # Per-read socket timeout.
        if isinstance(e, socket.timeout):
            return True

    # Fall back to the adapter's own RuntimeError classification. The worker
    # raises these for stalled connections and timed-out reads (retryable) but
    # also for malformed responses and hard-deadline stalls (not retryable).
    if isinstance(exc, RuntimeError):
        msg = str(exc).lower()
        if "unexpected llm response shape" in msg:
            return False  # malformed non-error response — a retry won't help
        # A hard-deadline stall ("exceeded hard deadline") is the ONE timeout
        # case that must NOT be retried: it means the model itself stalled for
        # the full generation_timeout_seconds on this exact prompt. Retrying the
        # same prompt will almost certainly stall the same way, so each retry
        # just burns another generation_timeout_seconds (3 x 240s = 720s in the
        # eval config) and stacks toward the case timeout, leaving abandoned
        # daemon threads holding streaming connections. Fail fast here and let
        # the orchestrator's wall-budget / recovery paths handle it cleanly.
        if "exceeded hard deadline" in msg:
            return False
        if "request failed" in msg or "timed out" in msg:
            return True
    return False


def _is_response_format_400(exc: BaseException) -> bool:
    """True when an HTTP 400 rejection is specifically about ``response_format``.

    Some servers (LM Studio) reject ``response_format: {"type": "json_object"}``
    for models that only accept ``json_schema`` or ``text``, returning a 400
    whose body names ``response_format``. The worker wraps the underlying
    :class:`HTTPError` in a ``RuntimeError`` (via ``raise ... from got``), so we
    inspect the cause chain AND the message for the 400 + response_format signal.
    """
    chain: list[BaseException] = [exc]
    cause = getattr(exc, "__cause__", None)
    if cause is not None:
        chain.append(cause)
    for e in chain:
        if isinstance(e, urllib.error.HTTPError) and e.code == 400:
            try:
                detail = e.read().decode("utf-8", errors="replace").lower()
            except Exception:  # noqa: BLE001
                detail = ""
            if "response_format" in detail:
                return True
        # Also match the wrapped message (some paths lose the HTTPError body).
        if isinstance(e, RuntimeError):
            msg = str(e).lower()
            if "400" in msg and "response_format" in msg:
                return True
    return False


def _with_retry(
    fn: Callable[[], T],
    *,
    attempts: int,
    base_delay: float,
    max_delay: float,
) -> T:
    """Call ``fn`` with exponential-backoff retries on transient failures.

    ``attempts`` is the total number of tries (1 = no retries). Between attempts
    we sleep ``random.uniform(0, min(max_delay, base_delay * 2**i))`` — full
    jitter, which spreads concurrent retries and bounds the worst-case delay by
    ``max_delay``. A non-retryable exception propagates immediately on the first
    occurrence; a retryable one is retried up to ``attempts`` times, after which
    the final exception propagates.

    :class:`Interrupted` (raised by the rebase/dry-run SIGTERM handler) is a
    BaseException, so it bypasses the ``except Exception`` here and propagates
    immediately — an interrupt must never be retried or swallowed.
    """
    last_exc: BaseException | None = None
    for i in range(max(1, attempts)):
        try:
            return fn()
        except Exception as exc:  # noqa: BLE001 - classified below
            last_exc = exc
            if not _is_retryable(exc):
                raise
            remaining = attempts - i - 1
            if remaining <= 0:
                _log.warning("LLM call failed after %d attempt(s): %s", attempts, exc)
                raise
            delay = random.uniform(0, min(max_delay, base_delay * (2 ** i)))
            _log.info(
                "LLM call failed (attempt %d/%d), retrying in %.1fs: %s",
                i + 1, attempts, delay, exc,
            )
            time.sleep(delay)
    assert last_exc is not None  # unreachable: loop runs >=1 and either returns or raises
    raise last_exc


class Interrupted(BaseException):
    """Raised when capybase is interrupted by a terminate signal (SIGTERM/SIGHUP)
    during a rebase/dry-run. Subclasses BaseException (NOT Exception) so the LLM
    retry wrapper's ``except Exception`` can't swallow it — an interrupt must
    propagate to the rebase path's abort handler immediately."""


class LLMResponse:
    """Normalized model response.

    ``mean_token_entropy`` is the logit-free, black-box uncertainty signal
    (TECP): the mean negative log-probability over the generated
    content tokens, reduced from per-token logprobs the API emits in each SSE
    delta. It is ``None`` when the API returned no logprobs (the default when
    ``capture_token_entropy`` is off, or the server doesn't support them).

    Degradation telemetry: ``finish_reason`` (stop/length/content_filter...),
    ``usage_prompt_tokens``/``usage_completion_tokens`` (parsed from the
    server's ``usage`` block when present), and ``latency_ms`` (wall time of
    the call). These diagnose empty-response pathology — ``stop`` with zero
    completion tokens is a prompt-shape refusal; ``length`` is a truncation;
    absent finish_reason with high latency is transport trouble.
    """

    def __init__(
        self,
        text: str,
        raw: dict[str, Any] | None = None,
        mean_token_entropy: float | None = None,
        finish_reason: str | None = None,
        usage_prompt_tokens: int | None = None,
        usage_completion_tokens: int | None = None,
        latency_ms: float | None = None,
    ) -> None:
        self.text = text
        self.raw = raw
        self.mean_token_entropy = mean_token_entropy
        self.finish_reason = finish_reason
        self.usage_prompt_tokens = usage_prompt_tokens
        self.usage_completion_tokens = usage_completion_tokens
        self.latency_ms = latency_ms


#: The finish reasons that mean a reply was cut off before its end: the
#: token budget spent, the server's own cap, or a content filter. Such a
#: reply is not an answer — a region cut mid-function splices as unbalanced
#: braces — and every seat that reads a finish reason reads this set.
TRUNCATED_FINISH = ("length", "max_tokens", "content_filter")


class LLMClient(Protocol):
    def complete(self, messages: list[dict[str, str]], *, model: str, temperature: float,
                 max_tokens: int, json_mode: bool) -> LLMResponse: ...

    def complete_many(self, messages: list[dict[str, str]], *, model: str, temperature: float,
                      max_tokens: int, json_mode: bool, n: int) -> list[LLMResponse]: ...


class OpenAICompatibleClient:
    def __init__(self, config: ModelConfig) -> None:
        self.config = config

    def complete(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> LLMResponse:
        try:
            return self._complete_with_json_mode(
                messages, model=model, temperature=temperature,
                max_tokens=max_tokens, json_mode=json_mode,
            )
        except RuntimeError as exc:
            # Some servers reject ``response_format: {"type": "json_object"}``
            # with HTTP 400 (e.g. LM Studio requires ``json_schema`` or ``text``
            # for certain models). That's a permanent per-request shape error,
            # not a transient fault — retrying identically won't help. Fall back
            # to a plain (text-mode) request: the tolerant JSON parser
            # (parse_resolution_json) handles prose-prefixed / fenced JSON, so
            # dropping server-side JSON constraining is safe. Only do this when
            # the failure looks like the response_format 400 (not a generic error).
            if json_mode and _is_response_format_400(exc):
                return self._complete_with_json_mode(
                    messages, model=model, temperature=temperature,
                    max_tokens=max_tokens, json_mode=False,
                )
            raise

    def _complete_with_json_mode(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            # Stream so a long generation keeps the socket active. Reasoning
            # models can take 60s+ to answer; a single blocking read on a flaky
            # link hits the kernel TCP timeout (ETIMEDOUT) mid-generation,
            # whereas streaming keeps the connection alive token-by-token.
            "stream": True,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        _maybe_request_logprobs(body, self.config)
        data = json.dumps(body).encode("utf-8")
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
            },
            method="POST",
        )
        # Run the blocking stream read in a daemon thread with a HARD join
        # deadline. This is the only fully robust guard against a stalled
        # socket: a connection can block inside urlopen()/header-read in a
        # half-open state where neither socket.timeout nor our in-loop deadline
        # fires. The thread is abandoned (daemon) if it doesn't return in time;
        # the partial connection leaks but the orchestrator never hangs.
        #
        # The whole attempt (build request → launch worker → fetch result) is
        # wrapped in _with_retry so a transient failure (connection reset,
        # 5xx) re-runs with a fresh request and worker thread. A hard-deadline
        # stall does NOT retry (the _is_retryable carve-out above: the same
        # prompt stalls the same way). Each retry is a brand-new connection;
        # a stalled daemon thread from a failed attempt is simply abandoned.
        return _with_retry(
            lambda: self._attempt(req, url, self._read_stream),
            attempts=self.config.retry_attempts,
            base_delay=self.config.retry_base_delay_seconds,
            max_delay=self.config.retry_max_delay_seconds,
        )

    def _attempt(
        self,
        req: urllib.request.Request,
        url: str,
        reader: Callable[[urllib.request.Request, str], Any],
    ) -> Any:
        """One generation attempt: launch a daemon-thread reader with a hard
        deadline and re-raise its result/exception. Shared by complete and
        complete_many so both get identical retry semantics.

        ``reader`` is ``_read_stream`` (single) or ``_read_many`` (batch); both
        take ``(req, url)``. The wall-clock deadline
        (``generation_timeout_seconds``) caps this single attempt; the caller's
        :func:`_with_retry` adds retries on top, each as a fresh connection.
        """
        import queue
        import threading

        result_q: queue.Queue = queue.Queue()

        def _worker() -> None:
            try:
                result_q.put(reader(req, url))
            except BaseException as exc:  # noqa: BLE001 - tunnel to main
                # RR39-79: BaseException too — the class's own
                # Interrupted, a KeyboardInterrupt, or a custom
                # BaseException in the reader died the daemon SILENTLY,
                # the queue never received a payload, and the main
                # thread blocked on get(timeout=...) for the full
                # generation window (240s) — an unresponsive pipeline
                # exactly when cancellation was requested.
                result_q.put(exc)

        worker = threading.Thread(target=_worker, daemon=True)
        worker.start()
        try:
            got = result_q.get(timeout=self.config.generation_timeout_seconds)
        except queue.Empty:
            raise RuntimeError(
                f"LLM request exceeded hard deadline "
                f"({self.config.generation_timeout_seconds}s); aborting stalled connection"
            )
        # RR39-79 carry (the review pass): the worker tunnels EVERY
        # BaseException — a KeyboardInterrupt/SystemExit/the class's
        # own Interrupted is NOT an Exception, and the old
        # isinstance(got, Exception) test RETURNED it to complete()
        # as if it were the reader's result (a fake LLMResponse, the
        # interrupt swallowed — both the retry docstring's and the
        # Interrupted docstring's pinned law broken).
        if isinstance(got, BaseException):
            if isinstance(got, Exception):
                raise RuntimeError(f"LLM request failed: {got}") from got
            raise got
        return got

    def complete_many(
        self,
        messages: list[dict[str, str]],
        *,
        model: str,
        temperature: float,
        max_tokens: int,
        json_mode: bool,
        n: int,
    ) -> list[LLMResponse]:
        """Draw ``n`` samples in a SINGLE request via the server's ``n`` param.

        Step 2 (parallel sampling): instead of firing ``n`` concurrent HTTP
        requests (which serialize to one batch slot on a single-GPU
        llama-server and pay ``n``× scheduling overhead), this issues one
        non-streaming request with ``"n": n``. The server draws all ``n``
        samples internally and returns them in one ``choices`` list — one
        network round-trip, server-side batch scheduling.

        Non-streaming is used deliberately: the early-termination optimization
        in ``_read_stream`` is per-completion, and interleaving ``n`` SSE
        choice streams adds complexity for little gain when the goal is simply
        to batch. The whole response is awaited once.

        Raises ``RuntimeError`` on HTTP/parse failure (same contract as
        ``complete``); callers fall back to the thread-pool path on error.
        """
        body: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "n": n,
        }
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        _maybe_request_logprobs(body, self.config)
        data = json.dumps(body).encode("utf-8")
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        req = urllib.request.Request(
            url,
            data=data,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.config.api_key}",
            },
            method="POST",
        )
        # Same deadline + retry wrapping as complete(). _read_many doesn't need
        # the url, but _attempt normalizes the call arity, so pass it anyway.
        try:
            return _with_retry(
                lambda: self._attempt(req, url, self._read_many),
                attempts=self.config.retry_attempts,
                base_delay=self.config.retry_base_delay_seconds,
                max_delay=self.config.retry_max_delay_seconds,
            )
        except RuntimeError as exc:
            # RR-F-14: the same response_format-400 fallback `complete`
            # carries — some servers (LM Studio) reject json_object with
            # HTTP 400 permanently; without the fallback here every
            # consensus batch degraded to N sequential completes, each
            # burning one 400 before its own fallback. (_attempt wraps
            # the HTTPError in RuntimeError; the matcher walks the chain.)
            if json_mode and _is_response_format_400(exc):
                return self.complete_many(
                    messages, model=model, temperature=temperature,
                    max_tokens=max_tokens, json_mode=False, n=n,
                )
            raise

    def _read_many(self, req: urllib.request.Request, url: str = "") -> list[LLMResponse]:
        """Non-streaming read returning one ``LLMResponse`` per choice.

        ``url`` is accepted for signature parity with :meth:`_read_stream` so a
        single :meth:`_attempt` path can call either reader; it's unused here.
        """
        import time as _time_lm
        _t0 = _time_lm.monotonic()
        try:
            with urllib.request.urlopen(
                req, timeout=self.config.generation_timeout_seconds
            ) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
        except socket.timeout as exc:
            raise RuntimeError(
                f"LLM request failed: socket read timed out after "
                f"{self.config.generation_timeout_seconds}s"
            ) from exc
        # RR25-25: a non-dict body (an error array, a scalar) is a
        # named transport failure — the old isinstance guard merely
        # SKIPPED the stamp and then crashed AttributeError at
        # raw.get
        if not isinstance(raw, dict):
            raise RuntimeError(
                "unexpected LLM response shape: "
                f"{type(raw).__name__}")
        raw["_latency_ms"] = (_time_lm.monotonic() - _t0) * 1000.0
        usage = raw.get("usage") or {}
        choices = raw.get("choices") or []
        out: list[LLMResponse] = []
        _batch_pt, _batch_ct = _typed_usage(usage)
        for ch in choices:
            try:
                text = ch["message"]["content"]
            except (KeyError, TypeError):
                continue
            # Non-streaming logprobs: choices[i].logprobs.content[] (OpenAI shape).
            mte: float | None = None
            ch_lp = (ch.get("logprobs") or {})
            if isinstance(ch_lp, dict):
                mte = _mean_token_entropy_from_logprobs(ch_lp.get("content") or [])
            out.append(LLMResponse(
                text=text or "", raw=raw, mean_token_entropy=mte,
                finish_reason=ch.get("finish_reason"),
                # §2.N's typed wall at the BATCH seat too (the fourth
                # usage intake): a NaN or string count rode raw into the
                # ledger's sum — a string raised TypeError inside the
                # charge and destroyed a successful N-sample response
                usage_prompt_tokens=_batch_pt,
                usage_completion_tokens=_batch_ct,
                latency_ms=_latency_ms(raw),
            ))
        return out

    def _read_stream(self, req: urllib.request.Request, url: str) -> LLMResponse:
        """Consume an SSE stream, accumulate content, and capture finish_reason.

        Behaviour:

        - **Early termination.** As soon as the accumulated text contains a
          complete, parseable ```json fenced block, we stop reading and close
          the connection. Reasoning models often babble on *after* emitting
          their answer; reading to the end wastes time and, over a flaky link,
          pushes the connection past a middlebox idle/duration limit. Closing
          early shortens the request from ~80s to the moment the answer lands.
        - **Timeouts.** A per-read socket timeout (``request_timeout_seconds``)
          and a hard wall-clock deadline (``generation_timeout_seconds``) guard
          against stalls. The deadline runs in the worker thread that wraps
          this method.

        Falls back to non-streaming if the server returns a non-SSE JSON body.
        """
        deadline = time.monotonic() + self.config.generation_timeout_seconds
        _t0 = time.monotonic()
        try:
            with urllib.request.urlopen(
                req, timeout=self.config.request_timeout_seconds
            ) as resp:
                ctype = resp.headers.get("Content-Type", "")
                if "text/event-stream" not in ctype and "application/x-ndjson" not in ctype:
                    # Server ignored stream=true and returned a single JSON object.
                    raw = json.loads(resp.read().decode("utf-8"))
                    if isinstance(raw, dict):
                        raw["_latency_ms"] = (time.monotonic() - _t0) * 1000.0
                    return _from_non_stream(raw)
                content_parts: list[str] = []
                finish_reason: str | None = None
                raw_meta: dict[str, Any] = {}
                early_stop = False
                token_nlls: list[float] = []
                prompt_tokens: int | None = None
                completion_tokens: int | None = None
                dropped_chunks = 0
                draining = False
                drain_deadline = 0.0
                _line_iter = iter(resp)
                while True:
                    try:
                        line = next(_line_iter)
                    except StopIteration:
                        break
                    except socket.timeout as exc:
                        if draining:
                            # RR38-10: the usage tail never came and the
                            # socket idled out mid-drain — the answer is
                            # already complete, so end quietly instead of
                            # converting a successful early-stop into a
                            # retryable transport failure.
                            break
                        raise RuntimeError(
                            f"LLM request failed: socket read timed out "
                            f"after {self.config.request_timeout_seconds}s"
                        ) from exc
                    except (http.client.IncompleteRead,
                            ConnectionResetError, OSError) as exc:
                        if draining:
                            # the review pass's second leg: ANY mid-drain
                            # transport error (the server closed after the
                            # answer: IncompleteRead, a reset) ends the
                            # read quietly — the same "answer already in
                            # hand" law as the timeout above; the old form
                            # let it discard the completed answer and
                            # classify retryable
                            break
                        raise RuntimeError(
                            f"LLM request failed: {exc}") from exc
                    # RR38-01: the in-stream raise carries the carve-out's
                    # own marker ("exceeded hard deadline") — this raise
                    # reaches the caller through _attempt's "LLM request
                    # failed: " wrap, whose phrase is exactly the
                    # classifier's RETRYABLE arm; without the marker the
                    # fail-fast stall was re-routed into the retry class
                    # and the ladder relit the same stalled prompt for
                    # another full generation window. (In drain mode the
                    # answer is already secured and the drain cap — not
                    # the generation deadline — governs the exit.)
                    if not draining and time.monotonic() > deadline:
                        raise RuntimeError(
                            "LLM generation exceeded hard deadline "
                            f"({self.config.generation_timeout_seconds}s) "
                            "without finishing"
                        )
                    if draining and time.monotonic() > drain_deadline:
                        # the review pass: the cap check must run on
                        # EVERY loop line — the keepalive (`:`), corrupt
                        # and non-dict branches below all `continue`
                        # before the in-drain check sat, so a server
                        # streaming protocol noise never hit the cap and
                        # the loop ran to the generation timeout (the
                        # answer was already complete)
                        break
                    line = line.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    if line.startswith(":"):
                        # an SSE comment/keepalive (`: ping`) — protocol
                        # noise, not a chunk; the bare-JSON branch would
                        # have counted it as a dropped (corrupt) chunk
                        # and a healthy drain reported garbage diagnostics
                        continue
                    if line.startswith("data:"):
                        payload = line[len("data:") :].strip()
                        if payload == "[DONE]":
                            break
                    else:
                        # RR37-09: a bare JSON object line is an NDJSON
                        # chunk — the content-type whitelist ROUTES
                        # application/x-ndjson into this reader, and the
                        # data:-only gate skipped every line, so a healthy
                        # NDJSON answer read as a silent EMPTY success
                        # (text='', finish_reason=None, no warning, no
                        # retry) — downstream parse failure and a
                        # misdiagnosis as model refusal.
                        payload = line
                    try:
                        chunk = json.loads(payload)
                    except json.JSONDecodeError:
                        # The notes' companion (RR37-09's seat): a corrupt
                        # chunk mid-stream is COUNTED, never silently
                        # dropped — "HEL" + <corrupt> + "O" assembled a
                        # parseable WRONG answer with zero signals; the
                        # count rides _accumulated so the response says
                        # what happened.
                        dropped_chunks += 1
                        continue
                    if not isinstance(chunk, dict):
                        # Extension VI's note: "ok" / [1] parse but are
                        # not chunks — chunk.get raised AttributeError
                        # out of a loop the outer except cannot catch.
                        dropped_chunks += 1
                        continue
                    if draining:
                        # RR38-10's drain: usage tail only. The usage
                        # block is the drain's exit — capture and stop,
                        # whether or not the cap has passed; otherwise
                        # bail at the cap. Post-answer content is babble
                        # and never joins the answer text.
                        _u = chunk.get("usage")
                        if isinstance(_u, dict):
                            _pt, _ct = _typed_usage(_u)
                            if _pt is not None:
                                prompt_tokens = _pt
                            if _ct is not None:
                                completion_tokens = _ct
                            raw_meta = chunk
                            break
                        if time.monotonic() > drain_deadline:
                            break
                        continue
                    choices = chunk.get("choices") or []
                    if choices:
                        delta = choices[0].get("delta") or {}
                        if "content" in delta and delta["content"]:
                            content_parts.append(delta["content"])
                        # Streaming per-token logprobs: delta.logprobs.content[].
                        # RR25-25: the TOKEN nlls ride, never the
                        # per-chunk means — a server batching
                        # multiple tokens per SSE chunk made the
                        # final average an average-of-averages (a
                        # 1-token chunk at 10.0 beside a 9-token
                        # chunk of zeros read 5.0, not 1.0)
                        if self.config.capture_token_entropy:
                            dlp = delta.get("logprobs")
                            if isinstance(dlp, dict):
                                token_nlls.extend(
                                    _extract_token_nlls(
                                        dlp.get("content") or []))
                        if choices[0].get("finish_reason"):
                            finish_reason = choices[0]["finish_reason"]
                    raw_meta = chunk
                    # RR25-25: streaming usage rides too — servers
                    # emit a final usage block (stream_options
                    # include_usage, or unconditionally); dropping
                    # it blinded cost/token accounting in streaming
                    # mode
                    _u = chunk.get("usage")
                    if isinstance(_u, dict):
                        _pt, _ct = _typed_usage(_u)
                        if _pt is not None:
                            prompt_tokens = _pt
                        if _ct is not None:
                            completion_tokens = _ct
                    # Early termination: as soon as a complete fenced JSON
                    # answer is present, stop reading. Closing the response
                    # context manager aborts the underlying connection.
                    accumulated = "".join(content_parts)
                    if _has_complete_answer(accumulated):
                        early_stop = True
                        if prompt_tokens is None or completion_tokens is None:
                            # RR38-10: a usage block can only arrive AFTER
                            # the answer's fence closes (servers emit it
                            # once generation finishes) — the old break
                            # exited before any usage-carrying chunk, so
                            # every fast-path call booked zero tokens in
                            # the cost ledger. Bounded drain: keep reading
                            # ONLY for the usage tail; the answer text is
                            # already complete and the fast path stays
                            # fast.
                            _drain_secs = getattr(
                                self.config,
                                "early_stop_usage_drain_seconds",
                                _USAGE_DRAIN_SECONDS)
                            draining = True
                            drain_deadline = time.monotonic() + _drain_secs
                            try:
                                # Best-effort: bound a SILENT server too —
                                # without this the drain's reads block
                                # until the per-read socket timeout.
                                # The connection closes right after, so
                                # the shortened read timeout leaks
                                # nothing. The per-read timeout follows
                                # the configured window (the review's
                                # note: the constant cut a longer
                                # configured drain at 2s mid-read).
                                resp.fp.raw._sock.settimeout(  # type: ignore[union-attr]
                                    max(_USAGE_DRAIN_SECONDS, _drain_secs))
                            except Exception:
                                pass
                            continue
                        break
                    # s27-85: NO md-metadata early-stop. The s27-83 shape
                    # heuristic (closed json fence + explanation key) was
                    # layout-blind and could truncate v6 planning drafts or
                    # md bodies containing embedded json — the efficiency
                    # gain never justified truncating a correct answer.
                    # markdown_code streams read to [DONE] by design.
        except socket.timeout as exc:
            raise RuntimeError(
                f"LLM request failed: socket read timed out after "
                f"{self.config.request_timeout_seconds}s"
            ) from exc
        text = "".join(content_parts)
        meta = {"finish_reason": finish_reason, "early_terminated": early_stop,
                "dropped_chunks": dropped_chunks}
        raw_meta.setdefault("_accumulated", meta)
        raw_meta.setdefault(
            "_latency_ms", (time.monotonic() - _t0) * 1000.0)
        mean_token_entropy = (
            sum(token_nlls) / len(token_nlls) if token_nlls else None
        )
        return LLMResponse(
            text=text, raw=raw_meta, mean_token_entropy=mean_token_entropy,
            finish_reason=finish_reason,
            usage_prompt_tokens=prompt_tokens,
            usage_completion_tokens=completion_tokens,
            latency_ms=_latency_ms(raw_meta),
        )


def _maybe_request_logprobs(body: dict[str, Any], config: ModelConfig) -> None:
    """When ``capture_token_entropy`` is on, ask the API for per-token logprobs.

    Mutates ``body`` in place. With ``top_logprobs=1`` each delta's logprobs
    entry carries the realized token's own logprob, whose negation is the
    per-token negative log-likelihood — the standard TECP "token-entropy"
    surrogate. No weights are read; this is purely the black-box API output.
    Omitted entirely from the body when the flag is off, so deployments that
    don't use entropy capture see an unchanged request shape.
    """
    if getattr(config, "capture_token_entropy", False):
        body["logprobs"] = True
        body["top_logprobs"] = 1


def _extract_token_nlls(entries: list[Any]) -> list[float]:
    """The per-token NLLs of a logprob-entry list, garbage
    filtered. RR25-25: booleans refuse by name (bool is an int
    subclass — True read as -1.0) and non-finite values refuse
    (a '-inf' logprob poisoned the mean with inf, 'nan' with
    nan — both escape every threshold comparison downstream)."""
    nlls: list[float] = []
    for ent in entries:
        if not isinstance(ent, dict):
            continue
        lp = ent.get("logprob")
        if lp is None or isinstance(lp, bool):
            continue
        try:
            val = -float(lp)
        except (TypeError, ValueError):
            continue
        if math.isfinite(val):
            nlls.append(val)
    return nlls


def _mean_token_entropy_from_logprobs(entries: list[Any]) -> float | None:
    """Reduce a sequence of per-token logprob entries to mean NLL.

    Each entry follows the OpenAI shape::

        {"token": "...", "logprob": -0.8, "bytes": [...], "top_logprobs": [...]}

    Returns the mean of ``-logprob`` over all entries, or ``None`` when the
    list is empty / malformed (e.g. the server didn't actually emit logprobs).
    """
    nlls = _extract_token_nlls(entries)
    if not nlls:
        return None
    return sum(nlls) / len(nlls)



def _has_complete_answer(accumulated: str) -> bool:
    """True once ``accumulated`` contains a complete, parseable answer.

    Accepts either a fenced json block (backtick or tilde fence) or bare
    JSON, as long as it parses
    to a dict with a ``resolved_text`` key. Partial JSON (still streaming)
    fails to parse and returns False, so this is safe to call on every chunk.
    The signal means the model has emitted its final answer and any further
    output is babble we can discard — letting the adapter close the
    connection immediately rather than reading trailing prose.
    """
    data, _ = _try_parse_complete(accumulated)
    return bool(data) and "resolved_text" in data


def _try_parse_complete(text: str) -> tuple[dict, list[str]]:
    """Lightweight parse for the streaming early-termination check.

    Uses strict json.loads + the balanced-object scan ONLY — NOT the json-repair
    pipeline or the quote-escaping pre-processor. Those operate on the FINAL
    complete response; running them on partial streaming text would corrupt it
    (the pre-processor would escape quotes in an incomplete string value). This
    returns True only when the accumulated text is already valid complete JSON.

    RR-F-14: REASONING GUARDS. (a) Reasoning models DRAFT the answer inside
    ``<think>`` blocks — a draft ``{"resolved_text": ...}`` mid-thinking is
    not the final answer (the model may revise or reject it); an UNCLOSED
    ``<think>`` means still-thinking → never terminate, and CLOSED think
    blocks are stripped so a superseded draft inside them cannot terminate
    either. (b) When a code fence is present the answer is fence-delimited —
    a balanced ``{...}`` dict in prose or merged code (markdown_code answers
    embedding files that CONTAIN such literals) is content, not the answer;
    the bare balanced-object scan runs only when there is no fence at all
    (bare-JSON streaming answers). Both guards only make the termination
    MORE conservative — the worst case is reading a little more stream.
    """

    # (a) strip CLOSED think blocks; bail on an UNCLOSED one.
    stripped = text
    while True:
        _start = stripped.find("<think>")
        if _start == -1:
            break
        _end = stripped.find("</think>", _start)
        if _end == -1:
            return {}, []          # still thinking — never terminate
        stripped = (stripped[:_start]
                    + stripped[_end + len("</think>"):])
    text = stripped

    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data, []
    except json.JSONDecodeError:
        pass
    # Fall back to the fenced/scan extraction (strict only, no repair).
    from capybase.adapters.parsers import (_extract_fenced,
                                           _find_balanced_objects,
                                           fence_closes,
                                           fence_opens,
                                           fence_run)

    # RR25-25: an UNCLOSED trailing fence means the model is STILL
    # WRITING — the last closed fence may be a superseded draft it
    # is about to replace (draft answer, then "now the real
    # answer" in a fresh fence); terminating on the closed one
    # truncated the real answer and returned the draft. The closer
    # law is the run-length one (fence_closes): a shorter run — a
    # three-tick line inside a four-tick fence — is content, and the
    # reply is still being written. (A per-line parity count of the
    # token read that interior line as the closer and let the stream
    # stop on the fragment.)
    _open_token = None
    for _line in text.split("\n"):
        if _open_token is not None:
            if fence_closes(_open_token, _line):
                _open_token = None
            continue
        _tok = fence_opens(_line)
        if _tok:
            # RR39-80: a SINGLE-LINE fence pair (```json {... } ```)
            # toggled once and left the walk open — the stream read to
            # network timeout thinking a code block was unclosed. An
            # even fence count on the line is a closed pair.
            if _line.strip().count(_tok) % 2 == 0:
                continue
            # the opener's FULL run (fence_run): the closer law is the
            # run-length one
            _open_token = fence_run(_line)
    if _open_token is not None:
        return {}, []

    fenced = _extract_fenced(text)
    if fenced is not None:
        try:
            data = json.loads(fenced)
            if isinstance(data, dict):
                return data, []
        except json.JSONDecodeError:
            pass
    elif "```" not in text and "~~~" not in text:
        # (b) NO fence marker anywhere (either fence char): a bare JSON
        # answer may be streaming — scan balanced objects. (Any fence —
        # complete or still-open — means the answer is fence-delimited;
        # dicts outside it are content: merged code, prose examples.)
        for cand in reversed(_find_balanced_objects(text)):
            try:
                data = json.loads(cand)
                if isinstance(data, dict):
                    return data, []
            except json.JSONDecodeError:
                pass
    return {}, []


def _from_non_stream(raw: dict[str, Any]) -> LLMResponse:
    try:
        text = raw["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"unexpected LLM response shape: {exc}") from exc
    finish = None
    try:
        finish = raw["choices"][0].get("finish_reason")
    except (KeyError, IndexError, TypeError):
        pass
    # §2.N companion (RR25-25's law at this intake): json.loads admits
    # NaN/Infinity, and a nonconforming server can send token counts as
    # strings or bools — any of these poisons the ledger's sum (a NaN
    # total never trips a budget comparison). The streaming seat's
    # typed wall, shared.
    _pt, _ct = _typed_usage(raw.get("usage"))
    # Non-streaming logprobs: choices[0].logprobs.content[] (OpenAI shape),
    # reduced as the batch seat and the stream reduce theirs. A server that
    # answers with one body carries the entropy the single path dropped.
    mte: float | None = None
    try:
        ch_lp = raw["choices"][0].get("logprobs")
    except (KeyError, IndexError, TypeError, AttributeError):
        ch_lp = None
    if isinstance(ch_lp, dict):
        mte = _mean_token_entropy_from_logprobs(ch_lp.get("content") or [])
    return LLMResponse(
        text=text, raw=raw, finish_reason=finish, mean_token_entropy=mte,
        usage_prompt_tokens=_pt,
        usage_completion_tokens=_ct,
        latency_ms=_latency_ms(raw),
    )


def _latency_ms(raw: dict[str, Any]) -> float | None:
    """Latency from the request-layer timing stamp, when present.

    The transport layer stamps ``raw["_latency_ms"]`` (monotonic wall time
    around the HTTP call) before handing the raw body to the response
    constructors; streaming responses have no usage block, so this is the
    only latency source there.
    """
    v = raw.get("_latency_ms") if isinstance(raw, dict) else None
    try:
        return float(v) if v is not None else None
    except (TypeError, ValueError):
        return None


def coerce_candidate_dict(
    raw_text: str, *, layout: str | None = None, repair_mode: str = "auto_repair"
) -> tuple[dict, list[str]]:
    """Parse + lightly normalize the model's response into candidate fields.

    ``layout`` is the active :class:`~capybase.prompt_profile.OutputLayout`
    value string (``"markdown_code"`` / ``"json_v6"`` / ``None``); it is
    forwarded to :func:`parse_resolution_json` so the markdown-code layout's
    raw-code-block response is extracted correctly. ``None`` (default) keeps
    the legacy JSON path.

    ``repair_mode`` (``"auto_repair"`` / ``"strict"``) gates the lenient
    json-repair tier. ``"strict"`` skips it; ``"auto_repair"`` (the default)
    is today's behavior.
    """
    data, warnings = parse_resolution_json(raw_text, layout=layout, repair_mode=repair_mode)
    if not data:
        return data, warnings
    # Normalize common alternate spellings.
    aliases = {
        "resolved": "resolved_text",
        "resolution": "resolved_text",
        "merged": "resolved_text",
        "confidence": "self_reported_confidence",
        "needsHuman": "needs_human",
        "preserved_current": "preserved_current_side",
        "preserved_replayed": "preserved_replayed_commit_side",
    }
    for src, dst in aliases.items():
        if src in data and dst not in data:
            data[dst] = data[src]
    return data, warnings
