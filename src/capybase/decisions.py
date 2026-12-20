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

Question versioning (per question, the wire-compatibility key):
``dq-1`` = the CHOICE kind (single choice among offered options);
``dq-2`` = + the CLAIM kind (COMPONENT relationship claims with
source-anchored identity, the M15-3 composition substrate). A server
that speaks only dq-1 rejects dq-2 questions and that rejection
surfaces fail-open as an ordinary error outcome.

The seats M15-2..M15-8 promised are LIVE: the orchestrator's
decision-seats client and its ask sites, composition_guard's consults,
the investigation seat, and observation's B-arm all ask questions
through ``ask_question`` here (readiness became requirement at
M15-10 — the pre-seat "configured-but-idle" posture is history).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from capybase.config import SystemOneConfig

#: The wire path appended to the provider's /v1 root.
SYSTEMONE_PATH = "/systemone"

#: The single-question handle in the server's named-questions map (the
#: contract is batch-shaped; v1 of this client sends ONE question per
#: request under this name — the measured questions_per_request cap).
WIRE_QUESTION_NAME = "q"

#: The criterion description for the NONE sentinel (criteria map
#: option-key -> human description; self-describing keys keep the
#: membership validation trivial).
_NONE_DESCRIPTION = "None of the provided options apply"


#: Sentinel option offered when a question admits "none of these" — the
#: M15-2 rule that NONE is an answer, not insufficient evidence.
NONE_OF_THE_ABOVE = "NONE_OF_THE_ABOVE"

#: Packet version for the v1 question vocabulary (single-choice).
QUESTION_VERSION = "dq-1"
#: dq-2 adds the CLAIM kind (COMPONENT relationship claims with
#: source-anchored identity — M15-2). The version rides per question:
#: a CHOICE question stays dq-1-compatible (its vocabulary is unchanged);
#: a CLAIM question is dq-2. A server that speaks only dq-1 rejects
#: claims and that rejection surfaces fail-open, never crashes.
CLAIM_VERSION = "dq-2"

#: The fixed verdict vocabulary for CLAIM questions. INSUFFICIENT_EVIDENCE
#: is a FIRST-CLASS verdict here — and it is a DIFFERENT concept from
#: NONE_OF_THE_ABOVE on choice questions (the M15 law: NONE means "no
#: offered candidate is right", which routes to M15-3 search expansion;
#: INSUFFICIENT_EVIDENCE means "the provided evidence cannot decide",
#: which routes to M15-4 discriminating-evidence acquisition). The two
#: must never be conflated downstream — this module keeps them distinct
#: constants with distinct wire spellings.
VERDICT_SUPPORTED = "SUPPORTED"
VERDICT_CONTRADICTED = "CONTRADICTED"
VERDICT_INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
CLAIM_VERDICTS = (VERDICT_SUPPORTED, VERDICT_CONTRADICTED,
                  VERDICT_INSUFFICIENT_EVIDENCE)
#: Semantic descriptions for the claim verdicts (the decision model
#: reads the DESCRIPTION, not our internal vocabulary).
_CLAIM_VERDICT_DESCRIPTIONS = {
    VERDICT_SUPPORTED: "the provided evidence confirms the claim",
    VERDICT_CONTRADICTED: "the provided evidence contradicts the claim",
    VERDICT_INSUFFICIENT_EVIDENCE: (
        "the provided evidence cannot decide the claim"),
}

#: The bounded relationship-predicate vocabulary for claims (M15-3's
#: compositional EvolutionHypothesis evaluates claims that use ONLY
#: these predicates — tiny, independently-evaluable transformations).
CLAIM_PREDICATES = (
    "MOVED_TO", "RENAMED_TO", "ARGUMENT_ADDED", "ARGUMENT_REMOVED",
    "RECEIVER_CHANGED", "RETURN_TYPE_CHANGED", "DELETED", "WRAPPED_BY",
    "DUPLICATED_BY", "BEHAVIOR_CHANGED",
)

#: Default local bounds (chars are packet-wide: question + options +
#: context + JSON overhead — the input limit includes question overhead).
#: A question packet's total-char budget (the M15-9 budget classes are
#: per-investigation; this is the transport-level bound a packet may
#: spend across all its questions).
DEFAULT_MAX_PACKET_TOTAL_CHARS = 24_000

# Error classes (stable strings; the journal and tests pin these).
ERR_NOT_READY = "not_configured"
ERR_KIND_UNSUPPORTED = "kind_unsupported_v1"
ERR_EMPTY_OPTIONS = "empty_options"
ERR_TOO_MANY_OPTIONS = "too_many_options"
ERR_TOO_MUCH_CONTEXT = "too_many_context_items"
ERR_PACKET_TOO_LARGE = "packet_exceeds_local_budget"
ERR_PACKET_BUDGET_EXHAUSTED = "packet_budget_exhausted"
ERR_BAD_ANCHOR = "invalid_source_anchor"
ERR_BAD_CLAIM = "invalid_claim"
ERR_PREDICATE_UNKNOWN = "predicate_outside_vocabulary"
ERR_MALFORMED_QUESTION = "malformed_question"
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
    try:
        # RR-F-15: the Request build is INSIDE the try — a scheme-less
        # or relative url (a misconfigured base_url) raises ValueError
        # ("unknown url type"), which must surface as TransportError
        # (the fail-open law: ask() never raises), never escape.
        req = urllib.request.Request(url, data=body, headers=dict(headers),
                                     method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise TransportError(f"http_{exc.code}") from exc
    except json.JSONDecodeError as exc:
        # RR58-34: JSONDecodeError SUBCLASSES ValueError — the broad
        # ValueError arm below shadowed this one, so a malformed body
        # was mislabeled "connection". The specific arm comes FIRST.
        raise TransportError(f"non-json response: {exc}") from exc
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
        raise TransportError(f"connection: {exc}") from exc


@dataclass
class SourceAnchor:
    """Where a question originates IN THE REPOSITORY (repo-code-is-data).

    Source-anchored identity: every CLAIM (and every candidate-bearing
    CHOICE constructed by M15-3+) names the repo path (and optionally
    symbol/line) it came from. Anchors never reference the oracle, the
    flight, or anything outside the working tree — the investigation
    asks about CODE, and this is the audit trail proving it.
    """

    repo_path: str
    symbol: str = ""
    line: int | None = None

    def problems(self) -> list[str]:
        probs = []
        if not self.repo_path or self.repo_path.startswith(("http:", "https:", "/")):
            probs.append("repo_path must be a non-empty RELATIVE repo path")
        if self.line is not None and self.line < 1:
            probs.append("line must be 1-based")
        return probs

    def to_body(self) -> dict[str, Any]:
        return {"repo_path": self.repo_path, "symbol": self.symbol,
                "line": self.line}


@dataclass
class ComponentClaim:
    """One tiny relationship claim — M15-3's composition unit.

    A claim is (subject anchor, predicate from the bounded vocabulary,
    object anchor, human-readable statement). An EvolutionHypothesis is
    MANY of these evaluated independently and combined deterministically
    — never one mutually-exclusive label. The verdict vocabulary is
    FIXED (:data:`CLAIM_VERDICTS`); the question author does not choose
    options for claims.
    """

    subject: SourceAnchor
    predicate: str
    obj: SourceAnchor
    statement: str = ""

    def problems(self) -> list[str]:
        probs = self.subject.problems() + self.obj.problems()
        if self.predicate not in CLAIM_PREDICATES:
            probs.append(
                f"predicate {self.predicate!r} outside the bounded "
                f"vocabulary {CLAIM_PREDICATES}")
        return probs


@dataclass
class DecisionQuestion:
    """One bounded, versioned question. dq-1: choice; dq-2: +claim."""

    text: str
    options: list[str]
    context: list[str] = field(default_factory=list)
    allow_none: bool = True
    kind: str = "choice"
    version: str = QUESTION_VERSION
    #: CLAIM questions (kind="claim") carry the claim + their anchor;
    #: options are IGNORED on claims (the verdict vocabulary is fixed).
    claim: ComponentClaim | None = None
    anchor: SourceAnchor | None = None
    #: An explicit index/name the caller uses to route the answer back
    #: (packets carry heterogeneous questions; never a wire field).
    key: str = ""
    #: Per-option SEMANTIC descriptions for the criteria map (the
    #: contract's design point: the server reads the DESCRIPTION to
    #: decide; keys are only the echo handle). Missing entries fall
    #: back to the self-describing key.
    criteria_descriptions: dict[str, str] = field(default_factory=dict)
    #: VERBATIM evidence lines riding the claim's STATE (retention law)
    evidence_lines: list[str] = field(default_factory=list)

    def allowed_answers(self) -> set[str]:
        if self.kind == "claim":
            # FIXED verdicts; NONE is not offered on claims — the
            # INSUFFICIENT_EVIDENCE verdict plays the abstention role.
            return set(CLAIM_VERDICTS)
        s = set(self.options)
        if self.allow_none:
            s.add(NONE_OF_THE_ABOVE)
        return s

    def packet_chars(self) -> int:
        """Size of the wire body — the budget unit (overhead included).

        A body that cannot be built (a malformed question — the
        context's items are count-guarded, not type-guarded) reports a
        size no budget admits, so every packet loop refuses the
        question locally: sizing never raises (the module's law)."""
        try:
            return len(json.dumps(self.to_body(model="")))
        except Exception:  # noqa: BLE001 — never raise out of sizing
            return sys.maxsize

    def to_body(self, *, model: str) -> dict[str, Any]:
        """The SYSTEMONE wire contract (the user's example, verbatim
        shape): ``state`` = the situation (our evidence context, one
        string); ``questions`` = a NAMED map, each question
        ``{type: choice, instructions, criteria: {key: description}}``.
        Criterion keys are the option strings themselves
        (self-describing — the server's answer echoes a key and the
        membership validation needs no mapping layer). Our internal
        kind/version tracking rides the question OBJECT, not the wire.
        """
        state_lines = list(self.context)
        if self.kind == "claim":
            c = self.claim
            state_lines.insert(0, (
                f"CLAIM: {c.subject.symbol} {c.predicate} "
                f"{c.obj.symbol} — {c.statement}"
                if c is not None else "CLAIM"))
            criteria = dict(_CLAIM_VERDICT_DESCRIPTIONS)
        else:
            criteria = {o: self.criteria_descriptions.get(o, o)
                        for o in self.options}
            if self.allow_none:
                criteria[NONE_OF_THE_ABOVE] = _NONE_DESCRIPTION
        # RR19-65: anchor/evidence_lines ride the state for BOTH kinds —
        # the dataclass documents them as question-level fields, but the
        # appends sat inside the claim branch (a choice question carrying
        # them would have serialized neither). CALIBRATION: every live
        # choice constructor passes its evidence through context=, so no
        # live payload changes — the fields now function as documented.
        if self.anchor is not None:
            state_lines.append(f"origin: {self.anchor.repo_path}")
        for ev_line in (self.evidence_lines or []):
            state_lines.append(ev_line)
        return {
            "model": model,
            "state": "\n".join(state_lines) or "(no additional context)",
            "questions": {
                WIRE_QUESTION_NAME: {
                    "type": "choice",
                    "instructions": self.text,
                    "criteria": criteria,
                }
            },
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
    if raw_p is not None and not isinstance(raw_p, dict):
        # RR38-34 (review pass): a PRESENT measurement of the wrong
        # shape (a list of pairs, a string) is corruption, not the
        # unmeasured state — None would pass the guard's `if not
        # probabilities` arm and authorize the swap; it takes the
        # corrupt sentinel the dict leg below already uses
        raw_p = {"__corrupt__": float("nan")}
    if isinstance(raw_p, dict):
        try:
            # RR23-27: the wire is untrusted — a JSON `true` is
            # isinstance-int (float(True) == 1.0: a boolean flag
            # inflated to absolute certainty, bypassing every
            # review threshold), and NaN/inf/out-of-range floats
            # poison every downstream sort and margin comparison.
            # The dict is the server's JOINT statement: one bad
            # entry refuses the whole dict (never a partially
            # trusted joint); the verbatim copy stays in .raw.
            probs: dict[str, float] = {}
            for k, v in raw_p.items():
                if isinstance(v, bool):
                    raise ValueError(
                        "probability value is a bool")
                fv = float(v)
                if not math.isfinite(fv) or not 0.0 <= fv <= 1.0:
                    raise ValueError(
                        "probability non-finite or out of [0, 1]")
                probs[str(k)] = fv
            probabilities = probs
        except (TypeError, ValueError):
            # RR38-34: corrupt is NOT the unmeasured state — None
            # passes the guard's `if not probabilities` arm and the
            # margin authorized a measurement the seat was required
            # to abstain from. The sentinel corrupt-dict rides the
            # guard's OWN isfinite wall (RR23-27's twin): one
            # non-finite value abstains, never authorizes.
            probabilities = {"__corrupt__": float("nan")}
            # verbatim copy stays in .raw
    confidence: float | None = None
    raw_c = payload.get("confidence")
    # RR23-27: same law on the scalar — bools are flags not scores,
    # and a score outside [0, 1] cannot be compared against the
    # module's [0, 1] thresholds; both read as UNMEASURED (None),
    # never coerced (the raw copy keeps what the server sent).
    if isinstance(raw_c, (int, float)) and not isinstance(raw_c, bool):
        fc = float(raw_c)
        if math.isfinite(fc) and 0.0 <= fc <= 1.0:
            confidence = fc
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
        return self.config.ready

    def endpoint(self) -> str:
        """``<base>/systemone`` — appended to the /v1 root, never replacing."""
        return self.config.base_url.rstrip("/") + SYSTEMONE_PATH

    def _bearer(self) -> str:
        """The key on the wire: the configured one, or the one the
        configured ``api_key_env`` names. A configuration that gave the
        variable's name alone sent every ask unauthenticated — ready, and
        refused by a key-checking endpoint with nothing to say why."""
        return self.config.api_key or os.environ.get(
            self.config.api_key_env, "").strip()

    # --- the one public call ------------------------------------------
    def ask(self, question: DecisionQuestion,
            *, unit_key: str = "session") -> DecisionOutcome:
        """unit_key: the budget accounting key (ignored by the bare
        client; the CachedClient chokepoint budgets per unit)."""
        started = time.monotonic()
        outcome = self._ask(question)
        outcome.latency_ms = round(
            (time.monotonic() - started) * 1000.0, 1)
        if self.on_event is not None:
            # RR58-34: telemetry never raises out of ask() (the
            # module's own never-raises law) — a raising sink is
            # swallowed, the outcome still returns.
            try:
                self.on_event(
                    "decision_outcome",
                    {"ok": outcome.ok, "error": outcome.error,
                     "latency_ms": outcome.latency_ms,
                     "kind": question.kind,
                     "version": question.version},
                )
            except Exception:  # noqa: BLE001
                pass
        return outcome

    # --- internals -----------------------------------------------------
    def _local_guard_refusal(
            self, question: DecisionQuestion) -> DecisionOutcome | None:
        """RR-F-15: the per-question LOCAL guards (readiness, claim
        shape, choice option bounds, context bounds) — extracted so
        _ask, ask_batch, and ask_packet apply the SAME refusals. The
        size refusal stays separate (:meth:`_local_size_refusal`)."""
        if not self.ready:
            return DecisionOutcome(
                ok=False, error=ERR_NOT_READY, question=question)
        if question.kind == "claim":
            probs = self._claim_problems(question)
            if probs:
                return DecisionOutcome(
                    ok=False, error=probs[0][0], error_detail=probs[0][1],
                    question=question)
        elif question.kind == "choice":
            if not question.options:
                return DecisionOutcome(
                    ok=False, error=ERR_EMPTY_OPTIONS, question=question)
            if len(question.options) > self.config.max_options:
                return DecisionOutcome(
                    ok=False, error=ERR_TOO_MANY_OPTIONS,
                    error_detail=str(len(question.options)),
                    question=question)
        else:
            return DecisionOutcome(
                ok=False, error=ERR_KIND_UNSUPPORTED, question=question)
        if len(question.context) > self.config.max_context_items:
            return DecisionOutcome(
                ok=False, error=ERR_TOO_MUCH_CONTEXT,
                error_detail=str(len(question.context)), question=question)
        return None

    def _ask(self, question: DecisionQuestion) -> DecisionOutcome:
        guard = self._local_guard_refusal(question)
        if guard is not None:
            return guard
        refusal = self._local_size_refusal(question)
        if refusal is not None:
            return refusal

        try:
            body = json.dumps(
                question.to_body(model=self.config.model)).encode("utf-8")
        except Exception as exc:  # noqa: BLE001 — the never-raises law
            # the body build sits outside the retry loop's transport
            # try, so a malformed question must be refused HERE — the
            # contract's locally-refused class, never a TypeError
            return DecisionOutcome(
                ok=False, error=ERR_MALFORMED_QUESTION,
                error_detail=str(exc), question=question)
        headers = {"Content-Type": "application/json"}
        _key = self._bearer()
        if _key:
            headers["Authorization"] = f"Bearer {_key}"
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
            # The server's response nests each named answer under
            # ``answers``; a FLAT payload (test stubs, older servers)
            # parses identically.
            inner = payload
            if isinstance(payload, dict) and isinstance(
                    payload.get("answers"), dict):
                inner = payload["answers"].get(WIRE_QUESTION_NAME, {})
            answer, err, detail = _parse_answer(
                inner, question.allowed_answers())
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

    # --- claims (dq-2) ---------------------------------------------------
    @staticmethod
    def _claim_problems(question: DecisionQuestion) -> list[tuple[str, str]]:
        """Local validation of a CLAIM question before the wire."""
        c = question.claim
        if c is None:
            return [(ERR_BAD_CLAIM, "kind=claim requires a ComponentClaim")]
        probs: list[tuple[str, str]] = []
        for label, anchor in (("subject", c.subject), ("object", c.obj)):
            for p in anchor.problems():
                probs.append((ERR_BAD_ANCHOR, f"{label}: {p}"))
        if c.predicate not in CLAIM_PREDICATES:
            probs.append((ERR_PREDICATE_UNKNOWN, c.predicate))
        if question.anchor is not None:
            for p in question.anchor.problems():
                probs.append((ERR_BAD_ANCHOR, f"origin: {p}"))
        if question.version != CLAIM_VERSION:
            probs.append((
                ERR_BAD_CLAIM,
                f"claim questions must carry version={CLAIM_VERSION}"))
        return probs

    # --- packets ----------------------------------------------------------
    def _local_size_refusal(
            self, question: DecisionQuestion) -> DecisionOutcome | None:
        """The per-question size guard (S31-C4: extracted so the batch
        path applies the SAME local refusal — a question too large for
        one request is too large for a batch slot; locally refused
        questions never reach the wire and never spend)."""
        try:
            body = json.dumps(
                question.to_body(model=self.config.model)).encode("utf-8")
        except Exception as exc:  # noqa: BLE001 — the never-raises law
            # an unbuildable body cannot be sized: refuse it with the
            # malformed-question class (same wall as _ask's build)
            return DecisionOutcome(
                ok=False, error=ERR_MALFORMED_QUESTION,
                error_detail=str(exc), question=question)
        if len(body) > self.config.max_packet_chars:
            return DecisionOutcome(
                ok=False, error=ERR_PACKET_TOO_LARGE,
                error_detail=f"{len(body)}>{self.config.max_packet_chars}",
                question=question)
        return None

    def ask_batch(self, questions: list[DecisionQuestion],
                  *, unit_key: str = "session",
                  ) -> list[DecisionOutcome] | None:
        """S31-C4 (the M15-2 docs' first-class shape): ONE wire request
        for N questions — the state is processed once, the questions
        ride as a named map, each answer returns under its name.

        Batchability: homogeneous non-claim questions only (a claim's
        state carries its own claim/evidence block — batching it with
        choice states muddies both). The shared state is the questions'
        contexts UNIONED in order (deduped) — every question's evidence
        rides, nothing is trimmed. Returns None when the batch cannot go
        (heterogeneous, empty, or the combined body exceeds the packet
        budget) — the caller falls back to per-question asks, never
        worse than today. A per-name parse failure yields that
        question's outcome only; a transport failure returns None (the
        caller's fallback spends per-question as today).
        """
        if len(questions) < 2:
            return None
        if any(q.kind == "claim" for q in questions):
            return None
        # RR-F-15: the batch path applies the SAME local laws as the
        # per-question path. An unconfigured client returns None (the
        # caller's per-question fallback returns ERR_NOT_READY for
        # each — and the transport never sees a "/systemone" url that
        # would raise ValueError out of the batch). A guard-violating
        # member (empty options, context overflow, unsupported kind)
        # returns None too: the fallback gives each question its
        # PRECISE refusal, and nothing reaches the wire.
        if not self.ready:
            return None
        for q in questions:
            if self._local_guard_refusal(q) is not None:
                return None
        _json_c4 = json  # RR58-34: the module import suffices

        state_lines: list[str] = []
        seen_lines: set[str] = set()
        qmap: dict[str, dict[str, Any]] = {}
        names: list[str] = []
        for i, q in enumerate(questions):
            for ln in q.context:
                if ln not in seen_lines:
                    seen_lines.add(ln)
                    state_lines.append(ln)
            name = q.key or f"q{i + 1}"
            while name in qmap:  # key collision — disambiguate
                name += "_"
            names.append(name)
            crit = {o: q.criteria_descriptions.get(o, o)
                    for o in q.options}
            if q.allow_none:
                crit[NONE_OF_THE_ABOVE] = _NONE_DESCRIPTION
            qmap[name] = {
                "type": "choice",
                "instructions": q.text,
                "criteria": crit,
            }
        body = {
            "model": self.config.model,
            "state": "\n".join(state_lines) or "(no additional context)",
            "questions": qmap,
        }
        wire = _json_c4.dumps(body).encode("utf-8")
        # RR-F-15: the docstring's promised combined-budget check —
        # each member under max_packet_chars does NOT bound the UNION
        # (contexts ride once, deduped, but grow with every question);
        # an oversize batch falls back to per-question asks, where the
        # packet budget abstains honestly. RR20-53: the UNION's bound
        # is the PACKET total (24k — QuestionPacket.max_total_chars'
        # own default), not the per-question max (6k): the old check
        # refused almost every legitimate 2-3 question batch and paid
        # 3-5 sequential round trips for one packet's worth of
        # questions.
        if len(wire) > DEFAULT_MAX_PACKET_TOTAL_CHARS:
            return None
        headers = {"Content-Type": "application/json"}
        _key = self._bearer()
        if _key:
            headers["Authorization"] = f"Bearer {_key}"
        try:
            payload = self._transport(
                self.endpoint(), wire, headers,
                self.config.request_timeout_seconds)
        except TransportError:
            return None
        if not isinstance(payload, dict):
            return None
        answers = payload.get("answers")
        if not isinstance(answers, dict):
            return None
        out: list[DecisionOutcome] = []
        for q, name in zip(questions, names):
            inner = answers.get(name, {})
            answer, err, detail = _parse_answer(
                inner, q.allowed_answers())
            if err is None:
                out.append(DecisionOutcome(
                    ok=True, answer=answer, attempts=1, question=q))
            else:
                out.append(DecisionOutcome(
                    ok=False, error=err, error_detail=detail,
                    attempts=1, question=q))
        return out

    def ask_packet(self, packet: QuestionPacket) -> PacketResult:
        """Ask every question in a packet, one per request (measured
        questions_per_request = 1), with a SHARED total-char budget.

        ABSTAIN, NEVER TRUNCATE: when the running total would exceed the
        packet budget, the remaining questions are abstained locally
        (error ``packet_budget_exhausted``, zero transport calls) — a
        question's content is never trimmed to squeeze under a limit,
        because a trimmed question is a DIFFERENT question.
        """
        results: list[DecisionOutcome] = []
        spent = 0
        # S31-C4: the batch first — ONE wire call for the packet's
        # questions (the docs' first-class shape; ~1% cost recovered).
        # The per-question LOCAL guards run BEFORE any wire attempt (a
        # locally refused question never reaches the wire and never
        # spends — the budget law); the packet budget guards the
        # COMBINED body; any batch-level miss (heterogeneous, oversize,
        # transport) falls back to the per-question path — never worse
        # than today.
        _refusals: dict[int, DecisionOutcome] = {}
        _sendable: list[DecisionQuestion] = []
        for _i, _q in enumerate(packet.questions):
            # RR-N-34: BOTH local guards, in _ask's order (guard then
            # size) — the size-only pre-filter left guard-violating
            # questions sendable, ask_batch's own guard loop returned
            # None for the WHOLE batch, and every valid question paid
            # its own sequential round-trip; on fully-refused packets
            # the sequential loop's budget pre-check also substituted
            # packet_budget_exhausted for the precise guard reason.
            _ref = self._local_guard_refusal(_q) \
                or self._local_size_refusal(_q)
            if _ref is not None:
                _refusals[_i] = _ref
            else:
                _sendable.append(_q)
        if _refusals and not _sendable:
            # RR-N-34: every question locally refused — the compiled
            # refusals ARE the answer (each with its precise reason);
            # no loop, no wire, no budget-class substitution.
            return PacketResult(
                packet=packet,
                outcomes=[_refusals[_i]
                          for _i in sorted(_refusals)])
        if _refusals and _sendable:
            _sub = QuestionPacket(
                questions=_sendable, purpose=packet.purpose,
                max_total_chars=packet.max_total_chars)
            _sub_res = self.ask_packet(_sub)
            _outs = list(_sub_res.outcomes)
            for _i in sorted(_refusals):
                _outs.insert(_i, _refusals[_i])
            return PacketResult(packet=packet, outcomes=_outs)
        if not _refusals:
            try:
                combined = sum(q.packet_chars() for q in packet.questions)
                if combined <= packet.max_total_chars:
                    batched = self.ask_batch(packet.questions)
                    if batched is not None:
                        return PacketResult(packet=packet, outcomes=batched)
            except Exception:  # noqa: BLE001 — batch is best-effort
                pass
        for q in packet.questions:
            need = q.packet_chars()
            if spent + need > packet.max_total_chars:
                results.append(DecisionOutcome(
                    ok=False, error=ERR_PACKET_BUDGET_EXHAUSTED,
                    error_detail=(f"{spent}+{need}>"
                                  f"{packet.max_total_chars}"),
                    question=q))
                continue
            out = self.ask(q)
            # Budget counts WIRE-ATTEMPTED questions only: a locally
            # refused question (attempts == 0 — never sent) spends
            # nothing; transport-failed attempts spend (the wire was
            # tried and the spend is real).
            if out.attempts > 0:
                spent += need
            results.append(out)
        return PacketResult(packet=packet, outcomes=results)


@dataclass
class QuestionPacket:
    """A bounded bundle of questions sharing one purpose and budget."""

    questions: list[DecisionQuestion]
    purpose: str = ""  # telemetry tag, e.g. "m15-3 candidate screening"
    max_total_chars: int = DEFAULT_MAX_PACKET_TOTAL_CHARS

    def __post_init__(self) -> None:
        if self.max_total_chars <= 0:
            raise ValueError("max_total_chars must be positive")


@dataclass
class PacketResult:
    """The packet's outcomes, positionally aligned with the questions."""

    packet: QuestionPacket
    outcomes: list[DecisionOutcome]

    @property
    def ok_count(self) -> int:
        return sum(1 for o in self.outcomes if o.ok)

    def by_key(self) -> dict[str, DecisionOutcome]:
        """Key-indexed view (questions without a key are omitted)."""
        return {q.key: o for q, o in zip(self.packet.questions, self.outcomes)
                if q.key}


class CachedClient:
    """The budgeted, cached CHOKEPOINT over a client.

    M15-8: the deterministic-replay law — a question whose wire body
    was asked before gets the CACHED answer verbatim; only OK answers
    cache (an error is NEVER sticky — an endpoint that was down may
    come up).

    M15-9: the six-limit Budget — every uncached ask passes
    :class:`Budget.refusal` first; a refusal returns a synthetic
    ABSTAINED outcome (error ``budget:<reason>``) WITHOUT touching
    the wire, and the circuit breaker (consecutive-failure threshold)
    turns a down endpoint into cheap local abstentions instead of a
    latency tax on every question. Cache hits spend nothing (a replay
    is not a question).
    """

    def __init__(self, inner: SystemOneClient,
                 budget: "Budget | None" = None) -> None:
        self.inner = inner
        self.budget = budget or Budget(
            questions_per_unit=inner.config.budget_questions_per_unit,
            questions_per_session=(
                inner.config.budget_questions_per_session),
            breaker_failures=inner.config.budget_breaker_failures,
            ask_wall_seconds=inner.config.budget_ask_wall_seconds,
            breaker_cooldown_seconds=(
                inner.config.budget_breaker_cooldown_seconds),
        )
        self._cache: dict[str, DecisionOutcome] = {}
        self.wire_calls = 0
        self.cache_hits = 0

    @property
    def ready(self) -> bool:
        return self.inner.ready

    def endpoint(self) -> str:
        return self.inner.endpoint()

    def ask(self, question: DecisionQuestion,
            *, unit_key: str = "session") -> DecisionOutcome:
        try:
            key = hashlib.sha256(json.dumps(
                question.to_body(model=self.inner.config.model),
                sort_keys=True).encode("utf-8")).hexdigest()
        except Exception as exc:  # noqa: BLE001 — the never-raises law
            # the cache key builds the same body the inner client does;
            # refusing here keeps the raise off the chokepoint (and the
            # budget untouched — no probe is admitted for this ask)
            return DecisionOutcome(
                ok=False, error=ERR_MALFORMED_QUESTION,
                error_detail=str(exc), question=question)
        hit = self._cache.get(key)
        if hit is not None:
            self.cache_hits += 1
            return hit
        if not self.inner.ready:
            return DecisionOutcome(
                ok=False, error=ERR_NOT_READY, question=question)
        refusal = self.budget.refusal(unit_key)
        if refusal is not None:
            return DecisionOutcome(
                ok=False, error=refusal, question=question)
        # RR40-08: an EXCEPTION does not release the probe — the client
        # may have touched the wire before raising (a custom transport, a
        # post-wire event hook), and releasing would re-admit a probe per
        # ask (the flood). The flight's admission deadline bounds it to
        # one cooldown. Only a returned attempts == 0 proves no wire.
        out = self.inner.ask(question)
        # RR4-23: a LOCAL refusal never reached the transport layer —
        # the inner client's guard checks (empty/bounded options,
        # context bounds, kind, size) refuse without a wire event, and
        # attempts is 0 exactly there (>= 1 on every wire event: the
        # retry loop counts each transport TRY, success or failure).
        # Counting a refusal as a wire call depleted packet budgets
        # (ask_packet charges on the wire_calls delta) and ticked the
        # ask-wall budget — even RESETTING the breaker's failure
        # streak — for questions that were never sent. The outer
        # gates (not-ready, budget refusal) already returned above.
        if out.attempts:
            self.wire_calls += 1
            self.budget._tick(
                unit_key,
                transport_failed=(
                    outcome_class(out) == OUTCOME_UNINFORMED),
                wall=out.latency_ms / 1000.0)
        else:
            # RR40-08: a locally refused probe proved nothing about the
            # endpoint — the next ask probes at once
            self.budget.release_probe()
        if out.ok:
            self._cache[key] = out
        return out

    def ask_packet(self, packet: "QuestionPacket", *,
                   unit_key: str = "session") -> "PacketResult":
        """S31-C4 review catch: the CHOKEPOINT's packet path. Every
        question passes through the cached, budgeted ``ask`` (the
        six-limit Budget, the cache, the circuit breaker, the ask-wall)
        — the batch stays a capability of the INNER client for direct
        holders. Without this override, a cached holder calling
        ask_packet raised AttributeError (and handing it the inner
        client would have bypassed the budget entirely on batched wire
        calls).

        RR-F-15: ``unit_key`` routes the budget (the hardcoded session
        bucket starved late forks from the shared pool), and the
        packet budget is ENFORCED here — the inner client's abstain-
        never-truncate law, counting WIRE-ATTEMPTED questions only
        (cache hits and local refusals spend nothing, mirroring
        ``ask``'s budget accounting).

        RR-N-28: the charge keys on the ``wire_calls`` DELTA, never
        ``out.attempts`` — a cache hit returns the original outcome
        VERBATIM (M15-8's law), and that outcome still carries the
        original ask's ``attempts >= 1``, so the attempts proxy
        charged every cached answer against ``max_total_chars`` (the
        cache gave zero budget relief; a replayed packet reserved
        budget for questions that spend nothing). The counter only
        moves past every local gate — its delta IS the wire event."""
        results: list[DecisionOutcome] = []
        spent = 0
        for q in packet.questions:
            need = q.packet_chars()
            if spent + need > packet.max_total_chars:
                results.append(DecisionOutcome(
                    ok=False, error=ERR_PACKET_BUDGET_EXHAUSTED,
                    error_detail=(f"{spent}+{need}>"
                                  f"{packet.max_total_chars}"),
                    question=q))
                continue
            before = self.wire_calls
            out = self.ask(q, unit_key=unit_key)
            if self.wire_calls > before:
                spent += need
            results.append(out)
        return PacketResult(packet=packet, outcomes=results)


# --- M15-9: budgets, the four failure outcomes, the circuit breaker -------------

#: THE FOUR FAILURE OUTCOMES (every decision failure maps to exactly
#: one; none of them is ever an instruction):
OUTCOME_OK = "OK"                      # an answer, membership-validated
OUTCOME_UNINFORMED = "UNINFORMED"      # transport/server fault: proceed
#                                     deterministically (fail-open — the
#                                     run behaves as if unasked)
OUTCOME_ABSTAINED = "ABSTAINED"        # the question was NOT asked: a
#                                     local budget/guard refusal (budget
#                                     exhausted, oversized packet, ...)
OUTCOME_REJECTED = "REJECTED"          # the server answered INVALIDLY
#                                     (malformed / out-of-options); the
#                                     answer is never an instruction —
#                                     CONFIDENCE IS NEVER AUTHORITY: a
#                                     0.99-confidence out-of-options
#                                     answer is rejected exactly like a
#                                     0.5 one (pinned).

#: error class -> outcome class (the complete mapping).
_OUTCOME_OF_ERROR = {
    ERR_NOT_READY: OUTCOME_UNINFORMED,
    ERR_TRANSPORT: OUTCOME_UNINFORMED,
    ERR_HTTP_STATUS: OUTCOME_UNINFORMED,
    ERR_KIND_UNSUPPORTED: OUTCOME_ABSTAINED,
    ERR_EMPTY_OPTIONS: OUTCOME_ABSTAINED,
    ERR_TOO_MANY_OPTIONS: OUTCOME_ABSTAINED,
    ERR_TOO_MUCH_CONTEXT: OUTCOME_ABSTAINED,
    ERR_PACKET_TOO_LARGE: OUTCOME_ABSTAINED,
    ERR_PACKET_BUDGET_EXHAUSTED: OUTCOME_ABSTAINED,
    ERR_BAD_ANCHOR: OUTCOME_ABSTAINED,
    ERR_BAD_CLAIM: OUTCOME_ABSTAINED,
    ERR_PREDICATE_UNKNOWN: OUTCOME_ABSTAINED,
    ERR_MALFORMED_QUESTION: OUTCOME_ABSTAINED,
    ERR_MALFORMED_ANSWER: OUTCOME_REJECTED,
    ERR_CHOICE_OUT_OF_OPTIONS: OUTCOME_REJECTED,
}


def outcome_class(outcome: DecisionOutcome) -> str:
    """Map an outcome to THE four (ok outcomes are OK). The class is
    telemetry/journal surface — control flow stays on the error
    strings (stable, pinned)."""
    if outcome.ok:
        return OUTCOME_OK
    base = (outcome.error or "").split(":")[0]
    if base == "budget":
        return OUTCOME_ABSTAINED   # every budget refusal is an abstain
    return _OUTCOME_OF_ERROR.get(base, OUTCOME_UNINFORMED)


class Budget:
    """The six limit classes (M15-9). Counted at the CHOKEPOINT — the
    CachedClient — so every question the session asks passes here.

    1. questions_per_unit   — a single unit's investigation ceiling
    2. questions_per_session— the whole-session ceiling (the economics
                              note: ~100 decisions < 1 generative
                              prompt; the default leaves headroom)
    3. packet_chars         — per-question (SystemOneConfig)
    4. packet_total_chars   — per-packet (QuestionPacket)
    5. breaker_failures    — consecutive transport failures that OPEN
                              the circuit (further asks ABSTAIN without
                              touching the wire — a down endpoint must
                              not tax every question)
    6. ask_wall_seconds     — cumulative ask wall-time ceiling
    """

    def __init__(self, *, questions_per_unit: int = 8,
                 questions_per_session: int = 200,
                 breaker_failures: int = 5,
                 ask_wall_seconds: float = 120.0,
                 breaker_cooldown_seconds: float = 30.0) -> None:
        self.questions_per_unit = questions_per_unit
        self.questions_per_session = questions_per_session
        self.breaker_failures = breaker_failures
        self.ask_wall_seconds = ask_wall_seconds
        self.breaker_cooldown_seconds = breaker_cooldown_seconds
        self.session_asks = 0
        self.unit_asks: dict[str, int] = {}
        self.consecutive_failures = 0
        self.breaker_open = False
        self.breaker_opened_at: float | None = None
        self.wall_spent = 0.0
        # RR40-08: the half-open probe is SINGLE-FLIGHT — without the
        # flag every concurrent ask slipping past the elapsed check
        # flooded the down endpoint; and a probe whose caller died
        # before any wire tick must not wedge the circuit open
        # forever, so the admission deadline bounds the flight.
        self._probe_in_flight = False
        self._probe_admitted_at: float | None = None
        self._probe_prev_opened_at: float | None = None

    def release_probe(self) -> None:
        """RR40-08: the admitted probe never reached the wire (a local
        refusal — the client returned attempts == 0): it proved nothing
        about the endpoint. Restore the pre-admission cooldown clock and
        clear the flight so the NEXT ask probes at once (without this
        the circuit stayed shut a full cooldown). No-op outside a
        flight."""
        if self._probe_in_flight:
            self._probe_in_flight = False
            self._probe_admitted_at = None
            self.breaker_opened_at = self._probe_prev_opened_at

    def _tick(self, unit_key: str, transport_failed: bool,
              wall: float) -> None:
        """Account one WIRE ask. Only TRANSPORT-class failures open the
        breaker — a rejecting endpoint is an answer-quality problem
        (calibration/REJECTED territory), not an availability problem;
        it must not trip the availability breaker."""
        # RR40-08: any accounted wire ask settles the probe flight
        self._probe_in_flight = False
        self._probe_admitted_at = None
        self.session_asks += 1
        self.unit_asks[unit_key] = self.unit_asks.get(unit_key, 0) + 1
        self.wall_spent += wall
        if transport_failed:
            self.consecutive_failures += 1
            if (self.consecutive_failures >= self.breaker_failures
                    and self.breaker_failures > 0):
                self.breaker_open = True
                self.breaker_opened_at = time.monotonic()
        else:
            self.consecutive_failures = 0
            self.breaker_open = False
            self.breaker_opened_at = None

    def refusal(self, unit_key: str) -> str | None:
        """Why the budget refuses the NEXT question (None = allowed).

        The HALF-OPEN PROBE: a breaker that never allowed another ask
        could never heal (healing needs a success tick), so a transient
        outage would kill decisions for the whole session. After the
        cooldown, ONE ask passes as the probe — success closes the
        breaker, failure re-arms the cooldown clock. Single-flight under
        the module's sequential-ask contract (one ask in flight —
        RR19-66); a zero cooldown admits every ask by configuration.
        """
        admit_probe = False
        if self.breaker_open:
            now = time.monotonic()
            elapsed = now - (self.breaker_opened_at or 0.0)
            if elapsed < self.breaker_cooldown_seconds:
                return "budget:circuit_open"
            if self._probe_in_flight:
                # one probe at a time; a flight older than a cooldown
                # is a wedged caller (died before any tick) — release
                # the barrier and admit a fresh probe rather than
                # holding the circuit open forever
                if (self._probe_admitted_at is not None
                        and now - self._probe_admitted_at
                        < self.breaker_cooldown_seconds):
                    return "budget:circuit_open"
            admit_probe = True
        if self.session_asks >= self.questions_per_session:
            return "budget:session_questions_exhausted"
        # RR15-28: "session" is the GLOBAL fallback key, not a conflict
        # unit — the per-unit cap choked session-level questions
        # (investigations, stall diagnosis) at 8 of the 200-question
        # session budget.
        if (unit_key != "session"
                and unit_key in self.unit_asks
                and self.unit_asks[unit_key] >= self.questions_per_unit):
            return "budget:unit_questions_exhausted"
        if self.wall_spent >= self.ask_wall_seconds:
            return "budget:ask_wall_exhausted"
        if admit_probe:
            # cooldown elapsed: this ask is the half-open probe —
            # single-flight, and the cooldown clock RE-ARMS so the next
            # ask cannot slip in behind it. Admitted only AFTER every
            # other gate passed: an ask refused by the question/wall
            # budget must never hold the flight.
            self._probe_prev_opened_at = self.breaker_opened_at
            self._probe_in_flight = True
            self._probe_admitted_at = now
            self.breaker_opened_at = now
        return None


def calibration_report(results: list[dict]) -> dict:
    """Abstention calibration (M15-9/M15-10): score a run of
    known-answer questions. Each result dict: {expected, outcome_class,
    choice?}. Answered-and-right / answered-and-wrong / abstained-
    uninformed-rejected partitions; NEVER a confidence number — the
    report counts answers, it does not score beliefs."""
    n = len(results)
    if not n:
        return {"questions": 0}
    answered = [r for r in results
                if r.get("outcome_class") == OUTCOME_OK]
    right = [r for r in answered if r.get("choice") == r.get("expected")]
    wrong = [r for r in answered if r.get("choice") != r.get("expected")]
    abst = [r for r in results
            if r.get("outcome_class") == OUTCOME_ABSTAINED]
    unin = [r for r in results
            if r.get("outcome_class") == OUTCOME_UNINFORMED]
    rej = [r for r in results
           if r.get("outcome_class") == OUTCOME_REJECTED]
    return {
        "questions": n,
        "answered": len(answered),
        "correct": len(right),
        "wrong": len(wrong),
        "abstained": len(abst),
        "uninformed": len(unin),
        "rejected": len(rej),
        "accuracy_when_answered": (
            round(len(right) / len(answered), 3) if answered else None),
        "abstention_rate": round(
            (len(abst) + len(unin) + len(rej)) / n, 3),
    }


# --- the reusable request path (one factory + one asking function) --------------

def build_client(systemone_cfg: SystemOneConfig) -> "CachedClient | None":
    """THE client factory every caller uses: a ready systemone config
    yields the budgeted cached chokepoint; anything else yields None
    (the caller's B-mode — absent is off, never an error)."""
    if systemone_cfg is None or not systemone_cfg.ready:
        return None
    return CachedClient(SystemOneClient(systemone_cfg))


def ask_question(client, question: DecisionQuestion,
                 *, unit_key: str = "session") -> DecisionOutcome:
    """THE asking path every caller uses. ``None`` client is the
    B-mode sentinel (a not_configured outcome — callers treat it as
    guidance-unavailable); a foreign client without the unit_key kwarg
    still works (the belt is here, once, not at every call site)."""
    if client is None:
        return DecisionOutcome(ok=False, error=ERR_NOT_READY,
                               question=question)
    try:
        return client.ask(question, unit_key=unit_key)
    except TypeError:
        return client.ask(question)
