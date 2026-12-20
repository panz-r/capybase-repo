"""M15-1 (absorbing S30-196 T1-T4): the Decisions provider capability.

Pins, all offline (a stubbed transport — no network):
- provider-file systemone section: parse, per-field precedence, the
  OPTIONAL rule (absent = off, never an error; llm stays required),
  and the half-pointer refusal (base_url without model),
- the adapter: endpoint join, verbatim answer carriage with
  membership validation, fail-open on every fault class, local budget
  guards BEFORE the wire, retry-vs-permanent classification, the
  telemetry hook, and the question version on the wire.
"""

from __future__ import annotations

import json

import pytest

from capybase.config import Config, SystemOneConfig
from capybase.decisions import (
    ERR_CHOICE_OUT_OF_OPTIONS,
    ERR_EMPTY_OPTIONS,
    ERR_HTTP_STATUS,
    ERR_KIND_UNSUPPORTED,
    ERR_NOT_READY,
    ERR_PACKET_TOO_LARGE,
    ERR_TOO_MANY_OPTIONS,
    ERR_TRANSPORT,
    NONE_OF_THE_ABOVE,
    QUESTION_VERSION,
    DecisionQuestion,
    SystemOneClient,
    TransportError,
)
from capybase.calibration_profile import ModelProfile
from capybase.provider_config import (
    ProviderError,
    apply_to_config,
    load_provider_file,
    profile_path_for,
    resolve_provider,
)


def _write_profile(config_dir) -> None:
    p = profile_path_for("e2b", config_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    ModelProfile(model="test-model", max_tokens=1234, json_mode=True,
                 generation_timeout_seconds=99).save(p)


def _write_provider(tmp_path, body: dict) -> str:
    p = tmp_path / "prov.json"
    p.write_text(json.dumps(body), encoding="utf-8")
    return str(p)


PROVIDER_BODY = {
    "profile": "e2b",
    "llm": {"base_url": "http://llm-host:8086/v1", "model": "chat"},
    "systemone": {
        "base_url": "http://decision-host:8080/v1",
        "model": "decision",
    },
}


class StubTransport:
    """Records calls; returns queued payloads or raises queued faults."""

    def __init__(self, payloads=None, faults=None):
        self.calls: list[dict] = []
        self._payloads = list(payloads or [])
        self._faults = list(faults or [])

    def __call__(self, url, body, headers, timeout):
        self.calls.append({"url": url,
                           "body": json.loads(body.decode("utf-8")),
                           "headers": dict(headers), "timeout": timeout})
        if self._faults:
            raise self._faults.pop(0)
        if self._payloads:
            return self._payloads.pop(0)
        return {"choice": "???"}


def _client(transport, **cfg_kw) -> SystemOneClient:
    base = {"base_url": "http://decision-host:8080/v1", "model": "decision"}
    base.update(cfg_kw)
    return SystemOneClient(SystemOneConfig(**base), transport=transport)


def _q(**kw) -> DecisionQuestion:
    args = {"text": "pick one", "options": ["a", "b"]}
    args.update(kw)
    return DecisionQuestion(**args)


# --- the key on the wire -------------------------------------------------


def test_the_key_named_by_api_key_env_rides_the_header(monkeypatch):
    """``api_key_env`` names the variable the key is read from. The
    configuration wrote the name and nothing at run time read it: a
    configuration that gave the name alone sent every ask with no
    Authorization header, and a key-checking endpoint refused each with
    nothing to say why. The header carries the configured key, or the
    variable's, on the single ask and on the batch."""
    monkeypatch.setenv("CB_TEST_DECISION_KEY", "from-the-environment")
    monkeypatch.delenv("CB_TEST_ABSENT_KEY", raising=False)
    stub = StubTransport(payloads=[
        {"choice": "a", "confidence": 0.9},
        {"answers": {"q1": {"choice": "a"}, "q2": {"choice": "b"}}}])
    named = _client(stub, api_key_env="CB_TEST_DECISION_KEY")
    assert named.ask(_q()).ok
    outcomes = named.ask_batch([_q(text="first"), _q(text="second")])
    assert outcomes is not None and [o.ok for o in outcomes] == [True, True]
    assert [c["headers"].get("Authorization") for c in stub.calls] == [
        "Bearer from-the-environment"] * 2
    # the configured key stands over the variable's
    stub = StubTransport(payloads=[{"choice": "a"}])
    _client(stub, api_key="literal",
            api_key_env="CB_TEST_DECISION_KEY").ask(_q())
    assert stub.calls[0]["headers"]["Authorization"] == "Bearer literal"
    # a variable that names nothing sends no header
    stub = StubTransport(payloads=[{"choice": "a"}])
    _client(stub, api_key_env="CB_TEST_ABSENT_KEY").ask(_q())
    assert "Authorization" not in stub.calls[0]["headers"]


# --- provider resolution ------------------------------------------------

def test_provider_file_systemone_section_parses(tmp_path):
    cfg = load_provider_file(_write_provider(tmp_path, PROVIDER_BODY))
    assert cfg.systemone_base_url == "http://decision-host:8080/v1"
    assert cfg.systemone_model == "decision"
    assert "file:" in cfg.provenance["systemone_base_url"]


def test_provider_file_without_systemone_is_fine_not_an_error(tmp_path, real_profile_loader):
    body = {k: v for k, v in PROVIDER_BODY.items() if k != "systemone"}
    cfg = load_provider_file(_write_provider(tmp_path, body))
    assert cfg.systemone_base_url == "" and cfg.systemone_model == ""
    # absent = off — and the OPTIONAL rule means resolve still succeeds
    # (the llm section carries the run), readiness off.
    _write_profile(tmp_path)
    resolved = resolve_provider(
        provider=_write_provider(tmp_path, body),
        environ={}, config_dir=tmp_path,
    )
    assert resolved.provider.systemone_base_url == ""


def test_systemone_env_beats_file_cli_beats_env(tmp_path, real_profile_loader):
    _write_profile(tmp_path)
    path = _write_provider(tmp_path, PROVIDER_BODY)
    r_env = resolve_provider(
        provider=path, environ={
            "CAPYBASE_SYSTEMONE_BASE_URL": "http://env-host:9/v1"},
        config_dir=tmp_path)
    assert r_env.provider.systemone_base_url == "http://env-host:9/v1"
    assert r_env.provider.provenance["systemone_base_url"] == "env"
    r_cli = resolve_provider(
        provider=path, systemone_base_url="http://cli:1/v1",
        environ={"CAPYBASE_SYSTEMONE_BASE_URL": "http://env-host:9/v1"},
        config_dir=tmp_path)
    assert r_cli.provider.systemone_base_url == "http://cli:1/v1"
    assert r_cli.provider.provenance["systemone_base_url"] == "cli"


def test_half_configured_systemone_is_refused(tmp_path):
    body = dict(PROVIDER_BODY)
    body["systemone"] = {"base_url": "http://decision-host:8080/v1"}
    with pytest.raises(ProviderError, match="systemone"):
        _write_profile(tmp_path)
        resolve_provider(provider=_write_provider(tmp_path, body),
                         environ={}, config_dir=tmp_path)


def test_describe_carries_decisions_readiness(tmp_path):
    cfg = load_provider_file(_write_provider(tmp_path, PROVIDER_BODY))
    line = cfg.describe()
    assert "decisions=decision@http://decision-host:8080/v1" in line
    # RR51-05: the seats are wired — the operator string says so
    assert "(decisions: wired)" in line
    body = {k: v for k, v in PROVIDER_BODY.items() if k != "systemone"}
    assert "decisions" not in load_provider_file(
        _write_provider(tmp_path, body)).describe()


def test_apply_to_config_populates_systemone(tmp_path, real_profile_loader):
    _write_profile(tmp_path)
    resolved = resolve_provider(
        provider=_write_provider(tmp_path, PROVIDER_BODY),
        environ={}, config_dir=tmp_path)
    cfg = Config()
    cfg, _overridden, _report = apply_to_config(cfg, resolved)
    assert cfg.systemone.base_url == "http://decision-host:8080/v1"
    assert cfg.systemone.model == "decision"
    assert cfg.systemone.ready
    assert "systemone.base_url" in cfg.value_sources


# --- the adapter ---------------------------------------------------------

def test_endpoint_appends_systemone_to_v1_root():
    t = StubTransport()
    c = _client(t)
    assert c.endpoint() == "http://decision-host:8080/v1/systemone"
    c.ask(_q())
    assert t.calls[0]["url"] == c.endpoint()
    # trailing-slash base must not double-slash
    c2 = _client(StubTransport(), base_url="http://h:1/v1/")
    assert c2.endpoint() == "http://h:1/v1/systemone"


def test_happy_path_carries_answer_verbatim():
    payload = {"choice": "a", "probabilities": {"a": 0.8, "b": 0.2},
               "confidence": 0.9, "extra": "kept"}
    t = StubTransport(payloads=[payload])
    out = _client(t).ask(_q())
    assert out.ok and out.attempts == 1
    assert out.answer.choice == "a"
    assert out.answer.probabilities == {"a": 0.8, "b": 0.2}
    assert out.answer.confidence == 0.9
    assert out.answer.raw["extra"] == "kept"  # verbatim carriage
    assert out.latency_ms >= 0.0


def test_question_wire_contract_matches_the_server():
    """The SYSTEMONE contract (the user's example): state string +
    named questions map with type/instructions/criteria; criterion
    keys ARE the options; NONE rides as a criterion when offered."""
    t = StubTransport(payloads=[{"choice": "a"}])
    _client(t).ask(_q(context=["ctx line"], allow_none=True))
    body = t.calls[0]["body"]
    assert body["model"] == "decision"
    assert body["state"] == "ctx line"
    q = body["questions"]["q"]
    assert q["type"] == "choice"
    assert q["instructions"] == "pick one"
    assert q["criteria"] == {"a": "a", "b": "b",
                             NONE_OF_THE_ABOVE:
                             "None of the provided options apply"}
    # allow_none=False drops the NONE criterion
    t2 = StubTransport(payloads=[{"choice": "a"}])
    _client(t2).ask(_q(allow_none=False))
    assert NONE_OF_THE_ABOVE not in (
        t2.calls[0]["body"]["questions"]["q"]["criteria"])


def test_answer_unwrapped_from_the_named_answers_map():
    """The server nests answers under answers.<name>; a flat payload
    still parses (stub/back-compat)."""
    nested = {"model": "decision", "answers": {"q": {
        "type": "choice", "choice": "a",
        "probabilities": {"a": 0.9}, "confidence": 0.8}},
        "usage": {"input_tokens": 10}}
    t = StubTransport(payloads=[nested])
    out = _client(t).ask(_q())
    assert out.ok and out.answer.choice == "a"
    assert out.answer.probabilities == {"a": 0.9}
    assert out.answer.confidence == 0.8


def test_unoffered_choice_is_rejected_fail_open():
    # SystemOne never invents symbols: an answer naming an unoffered
    # option is a fault, not an answer.
    t = StubTransport(payloads=[{"choice": "made_up_symbol"}])
    out = _client(t).ask(_q())
    assert not out.ok and out.error == ERR_CHOICE_OUT_OF_OPTIONS
    assert out.error_detail == "made_up_symbol"
    assert out.answer is None


def test_none_of_the_above_is_a_valid_answer():
    t = StubTransport(payloads=[{"choice": NONE_OF_THE_ABOVE}])
    out = _client(t).ask(_q())
    assert out.ok and out.answer.choice == NONE_OF_THE_ABOVE
    # without the none option offered, the same answer is a fault
    t2 = StubTransport(payloads=[{"choice": NONE_OF_THE_ABOVE}])
    out2 = _client(t2).ask(_q(allow_none=False))
    assert not out2.ok and out2.error == ERR_CHOICE_OUT_OF_OPTIONS


def test_transient_fault_retries_then_succeeds():
    t = StubTransport(payloads=[{"choice": "a"}],
                      faults=[TransportError("connection: reset")])
    out = _client(t).ask(_q())
    assert out.ok and out.attempts == 2 and len(t.calls) == 2


def test_4xx_is_permanent_no_retry():
    t = StubTransport(faults=[TransportError("http_400")])
    out = _client(t).ask(_q())
    assert not out.ok
    assert out.error == f"{ERR_HTTP_STATUS}:400"
    assert len(t.calls) == 1  # a permanent fault never burns retries


def test_all_attempts_fail_fail_open():
    t = StubTransport(faults=[TransportError("connection: x")] * 5)
    out = _client(t).ask(_q())
    assert not out.ok and out.error == ERR_TRANSPORT
    assert out.attempts == 2  # default retry_attempts


def test_oversized_packet_refused_locally_before_wire():
    t = StubTransport()
    big = "x" * 7000
    out = _client(t).ask(_q(text=big))
    assert not out.ok and out.error == ERR_PACKET_TOO_LARGE
    assert out.attempts == 0 and not t.calls  # NO network call


def test_option_and_context_and_kind_guards():
    t = StubTransport()
    c = _client(t)
    assert c.ask(_q(options=[])).error == ERR_EMPTY_OPTIONS
    assert c.ask(_q(options=[str(i) for i in range(17)])).error == (
        ERR_TOO_MANY_OPTIONS)
    assert c.ask(DecisionQuestion(
        text="t", options=["a"], kind="component")).error == (
        ERR_KIND_UNSUPPORTED)
    assert not t.calls


def test_not_ready_returns_not_configured():
    out = SystemOneClient(SystemOneConfig()).ask(_q())
    assert not out.ok and out.error == ERR_NOT_READY


def test_malformed_answers_fail_open():
    for payload in (None, [], {"no_choice": 1}, {"choice": 3}):
        t = StubTransport(payloads=[payload])
        out = _client(t).ask(_q())
        assert not out.ok
        assert out.error == "malformed_answer"


def test_unparseable_probabilities_keep_answer_ok_verbatim_in_raw():
    payload = {"choice": "a", "probabilities": {"a": "high"},
               "confidence": "sure"}
    t = StubTransport(payloads=[payload])
    out = _client(t).ask(_q())
    assert out.ok and out.answer.choice == "a"
    # MOVED-LAW (RR38-34): corrupt is NOT the unmeasured state — the
    # sentinel corrupt-dict rides (the margin guard's isfinite wall
    # abstains on it); None was the old collapse that let the guard's
    # `if not probabilities` arm authorize the measurement.
    assert out.answer.probabilities is not None
    assert not all(isinstance(v, float) and v == v
                   for v in out.answer.probabilities.values())  # nan
    assert out.answer.confidence is None
    assert out.answer.raw["probabilities"] == {"a": "high"}


def test_telemetry_hook_fires_on_terminal_outcome():
    events = []
    t = StubTransport(payloads=[{"choice": "a"}])
    c = _client(t)
    c.on_event = lambda ev, detail: events.append((ev, detail))
    c.ask(_q())
    assert len(events) == 1 and events[0][1]["ok"] is True
    c2 = _client(StubTransport(), max_packet_chars=10)
    c2.on_event = lambda ev, detail: events.append((ev, detail))
    c2.ask(_q())
    assert events[-1][1]["ok"] is False
    assert events[-1][1]["error"] == ERR_PACKET_TOO_LARGE


# --- M15-2: COMPONENT claims + packets (dq-2) -----------------------------

from capybase.decisions import (  # noqa: E402
    CLAIM_PREDICATES,
    CLAIM_VERDICTS,
    CLAIM_VERSION,
    ERR_BAD_ANCHOR,
    ERR_BAD_CLAIM,
    ERR_PACKET_BUDGET_EXHAUSTED,
    ERR_PREDICATE_UNKNOWN,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
    ComponentClaim,
    PacketResult,
    QuestionPacket,
    SourceAnchor,
)


def _claim_question(**kw) -> DecisionQuestion:
    claim = ComponentClaim(
        subject=SourceAnchor(repo_path="src/lib.cpp", symbol="Foo::bar"),
        predicate="MOVED_TO",
        obj=SourceAnchor(repo_path="src/new.cpp", symbol="Baz::bar"),
        statement="Foo::bar moved to Baz::bar",
    )
    args = {"text": "Is this claim supported by the context?",
            "options": [], "kind": "claim", "version": CLAIM_VERSION,
            "claim": claim}
    args.update(kw)
    for k, v in kw.items():
        if k == "claim" and isinstance(v, dict):
            args["claim"] = ComponentClaim(**v)
    return DecisionQuestion(**args)


def test_claim_wire_body_carries_claim_and_fixed_verdicts():
    t = StubTransport(payloads=[{"choice": VERDICT_SUPPORTED}])
    out = _client(t).ask(_claim_question())
    assert out.ok and out.answer.choice == VERDICT_SUPPORTED
    body = t.calls[0]["body"]
    q = body["questions"]["q"]
    assert set(q["criteria"]) == set(CLAIM_VERDICTS)
    assert NONE_OF_THE_ABOVE not in q["criteria"]  # claims never offer NONE
    # the claim rides the state (the situation), verbatim
    assert "CLAIM: Foo::bar MOVED_TO Baz::bar" in body["state"]


def test_claim_verdict_membership_is_the_fixed_triple():
    # a verdict outside the fixed triple is a fault, not an answer
    t = StubTransport(payloads=[{"choice": "PROBABLY"}])
    out = _client(t).ask(_claim_question())
    assert not out.ok and out.error == ERR_CHOICE_OUT_OF_OPTIONS
    # INSUFFICIENT_EVIDENCE is a first-class claim verdict
    t2 = StubTransport(payloads=[{"choice": VERDICT_INSUFFICIENT_EVIDENCE}])
    out2 = _client(t2).ask(_claim_question())
    assert out2.ok and out2.answer.choice == VERDICT_INSUFFICIENT_EVIDENCE


def test_none_is_not_a_claim_answer_the_distinction_law():
    # NONE on a claim is REJECTED: "no candidate matches" is a CHOICE-
    # question concept (-> M15-3 expansion); claims abstain via
    # INSUFFICIENT_EVIDENCE. The two must never be conflated.
    t = StubTransport(payloads=[{"choice": NONE_OF_THE_ABOVE}])
    out = _client(t).ask(_claim_question())
    assert not out.ok and out.error == ERR_CHOICE_OUT_OF_OPTIONS
    assert NONE_OF_THE_ABOVE != VERDICT_INSUFFICIENT_EVIDENCE


def test_claim_local_guards_no_transport():
    t = StubTransport()
    c = _client(t)
    # no claim payload
    out = c.ask(DecisionQuestion(text="t", options=[], kind="claim",
                                 version=CLAIM_VERSION))
    assert out.error == ERR_BAD_CLAIM
    # predicate outside the bounded vocabulary
    out2 = c.ask(_claim_question(
        claim={"subject": SourceAnchor(repo_path="a.cpp"),
               "predicate": "TELEPORTED_TO",
               "obj": SourceAnchor(repo_path="b.cpp")}))
    assert out2.error == ERR_PREDICATE_UNKNOWN
    # absolute/URL anchors are refused (repo-relative identity only)
    out3 = c.ask(_claim_question(
        claim={"subject": SourceAnchor(repo_path="http://x/y.cpp"),
               "predicate": "MOVED_TO",
               "obj": SourceAnchor(repo_path="b.cpp")}))
    assert out3.error == ERR_BAD_ANCHOR
    # wrong version
    out4 = c.ask(_claim_question(version="dq-1"))
    assert out4.error == ERR_BAD_CLAIM
    assert not t.calls  # every refusal happened BEFORE the wire


def test_choice_and_claim_share_one_wire_shape():
    """Both our question kinds ride the SAME server contract — the
    kind/version distinction is our internal tracking, not the wire's."""
    t = StubTransport(payloads=[{"choice": VERDICT_SUPPORTED}])
    _client(t).ask(_claim_question())
    t2 = StubTransport(payloads=[{"choice": "a"}])
    _client(t2).ask(_q())
    assert set(t.calls[0]["body"]) == set(t2.calls[0]["body"])


def test_packet_abstains_never_truncates():
    t = StubTransport(payloads=[{"choice": "a"}])
    c = _client(t)
    small = _q(text="small", key="s")
    big = _q(text="y" * 5000, key="b")  # fits alone, not after `small`
    pkt = QuestionPacket(questions=[small, big], purpose="test",
                         max_total_chars=small.packet_chars() + 100)
    res = c.ask_packet(pkt)
    assert res.ok_count == 1
    assert len(res.outcomes) == 2
    assert res.outcomes[0].ok
    assert res.outcomes[1].error == ERR_PACKET_BUDGET_EXHAUSTED
    assert len(t.calls) == 1  # the abstained question never hit the wire
    # never truncated: the abstained question's text is intact
    assert res.outcomes[1].question.text == "y" * 5000


def test_packet_locally_refused_question_never_touches_wire():
    # a per-question local refusal (oversized) is ask()'s own guard; the
    # packet-level budget is the coarse pre-filter above it. Either way
    # the wire is never touched for a refused question.
    t = StubTransport()
    c = _client(t, max_packet_chars=50)
    pkt = QuestionPacket(questions=[_q(text="y" * 200, key="big")],
                         purpose="test", max_total_chars=24_000)
    res = c.ask_packet(pkt)
    assert not res.outcomes[0].ok
    assert res.outcomes[0].error == ERR_PACKET_TOO_LARGE
    assert not t.calls


def test_packet_by_key_and_ok_count():
    # S31-C4: the packet rides ONE batched request — the stub answers
    # both named questions in one payload (the docs' first-class shape)
    t = StubTransport(payloads=[{"answers": {
        "first": {"choice": "a"}, "second": {"choice": "b"}}}])
    res = _client(t).ask_packet(QuestionPacket(
        questions=[_q(key="first"), _q(key="second", options=["b", "c"])]))
    assert res.ok_count == 2
    assert len(t.calls) == 1
    by = res.by_key()
    assert by["first"].answer.choice == "a"
    assert by["second"].answer.choice == "b"


def test_packet_total_must_be_positive():
    import pytest as _pytest
    with _pytest.raises(ValueError):
        QuestionPacket(questions=[], max_total_chars=0)


def test_claim_predicates_are_the_bounded_vocabulary():
    assert "MOVED_TO" in CLAIM_PREDICATES and "RENAMED_TO" in CLAIM_PREDICATES
    assert len(CLAIM_PREDICATES) == 10


# --- review fixes (S30-202) ---------------------------------------------------

def test_packet_locally_refused_question_spends_no_budget():
    """A locally-refused question (attempts == 0, never sent) must not
    consume the packet budget — the next question still goes out."""
    t = StubTransport(payloads=[{"choice": "a"}])
    c = _client(t, max_packet_chars=350)
    big = _q(text="y" * 400, key="refused")  # refused by ask() itself
    small = _q(text="ok", key="fits")
    # the PACKET budget fits BOTH questions (the pre-filter passes the
    # big one); only ask()'s per-question guard refuses it — so the pin
    # isolates budget accounting from the per-question cap
    res = c.ask_packet(QuestionPacket(
        questions=[big, small], purpose="test", max_total_chars=10_000))
    assert res.outcomes[0].error == ERR_PACKET_TOO_LARGE
    assert res.outcomes[0].attempts == 0
    assert res.outcomes[1].ok                 # still attempted
    assert len(t.calls) == 1                  # exactly one wire question


def test_provider_show_masks_both_key_classes():
    """s27-82: real keys never reach terminal scrollback — the JSON view
    masks the LLM key AND the decisions key; --shell stays real."""
    from capybase.cli import _mask_secret
    assert _mask_secret("sk-0123456789abcdef") == "sk-0***ef"
    assert _mask_secret("short") == "***"
    # the field is in the dump surface (asdict) so masking must see it
    import dataclasses as _dc
    from capybase.provider_config import ProviderConfig
    assert "systemone_api_key" in {f.name for f in _dc.fields(ProviderConfig)}


# --- S30-221: the reusable request path ------------------------------------------

def test_build_client_factory():
    from capybase.decisions import CachedClient, build_client
    assert build_client(None) is None                    # B-mode sentinel
    empty = build_client(SystemOneConfig())              # not ready
    assert empty is None
    ready = build_client(SystemOneConfig(
        base_url="http://d:1/v1", model="decision"))
    assert isinstance(ready, CachedClient) and ready.ready


def test_ask_question_the_one_path():
    from capybase.decisions import ask_question, build_client
    q = _q()
    assert ask_question(None, q).error == ERR_NOT_READY  # B-mode sentinel
    cached = build_client(SystemOneConfig(
        base_url="http://d:1/v1", model="decision"))
    t = StubTransport(payloads=[{"choice": "a"}])
    cached.inner._transport = t
    out = ask_question(cached, q, unit_key="u1")
    assert out.ok and cached.budget.unit_asks.get("u1") == 1


def test_screen_caps_options_with_disclosure():
    """The C-run find: real trees surface dozens of candidates; an
    uncapped option list blows the client's option guard and abstains
    the screen. The cap is deterministic, and the truncation is
    DISCLOSED in the state."""
    from capybase.investigation import (
        Correspondence, InvestigationLoop)
    from capybase.search_expansion import SearchExpander
    cands = [Correspondence(symbol="T", repo_path=f"src/f{i}.cpp",
                            line=i + 1, line_text=f"def {i}",
                            chosen_by="deterministic")
             for i in range(25)]
    loop = InvestigationLoop(None, SearchExpander("."))
    q = loop._screen_question("T", cands, [])
    # the cap governs CANDIDATES; the insufficient answer-mode rides
    # alongside them (S30-236) — 12 keys + INSUFFICIENT_EVIDENCE
    cand = [o for o in q.options if o != "INSUFFICIENT_EVIDENCE"]
    assert len(cand) == InvestigationLoop.SCREEN_OPTION_CAP == 12
    assert "INSUFFICIENT_EVIDENCE" in q.options
    assert any("25 candidates surfaced" in c for c in q.context)
    assert q.options[0].startswith("src/f0.cpp")
