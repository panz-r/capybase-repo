"""S31-C4 — packet batching: ONE wire request per packet."""

from __future__ import annotations

import json

from capybase.decisions import (
    DecisionQuestion, QuestionPacket, SystemOneClient, SystemOneConfig)


def _client(answers: dict, calls: list):
    def transport(url, body, headers, timeout):
        calls.append(json.loads(body.decode("utf-8")))
        return {"answers": answers}

    return SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="m",
                        retry_attempts=1),
        transport=transport)


def _q(key: str, text: str, options=("a", "b")):
    return DecisionQuestion(
        text=text, options=list(options), kind="choice",
        allow_none=False, key=key, context=[f"ctx-{key}"])


def test_s31_c4_batch_one_wire_call_for_n_questions():
    calls: list = []
    c = _client({"q1": {"choice": "a"}, "q2": {"choice": "b"}}, calls)
    pkt = QuestionPacket(
        questions=[_q("q1", "first?"), _q("q2", "second?")],
        purpose="s31-c4")
    res = c.ask_packet(pkt)
    assert [o.ok for o in res.outcomes] == [True, True]
    assert res.outcomes[0].answer.choice == "a"
    assert res.outcomes[1].answer.choice == "b"
    assert len(calls) == 1
    body = calls[0]
    assert set(body["questions"]) == {"q1", "q2"}
    assert "ctx-q1" in body["state"] and "ctx-q2" in body["state"]


def test_s31_c4_batch_falls_back_per_question():
    calls: list = []

    def transport(url, body, headers, timeout):
        calls.append(json.loads(body.decode("utf-8")))
        b = calls[-1]
        if len(b.get("questions", {})) > 1:
            raise RuntimeError("http_500: boom")
        name = next(iter(b["questions"]))
        return {"answers": {name: {"choice": "a"}}}

    c = SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="m",
                        retry_attempts=1), transport=transport)
    pkt = QuestionPacket(questions=[_q("q1", "first?"), _q("q2", "second?")])
    res = c.ask_packet(pkt)
    assert [o.ok for o in res.outcomes] == [True, True]
    assert len(calls) == 3


def test_s31_c4_claims_never_batch():
    from capybase.decisions import ComponentClaim, SourceAnchor
    claim_q = DecisionQuestion(
        text="Is the claim supported?", options=[], kind="claim",
        claim=ComponentClaim(
            subject=SourceAnchor(repo_path="a", symbol="X"),
            predicate="MOVED_TO",
            obj=SourceAnchor(repo_path="b", symbol="Y")))
    c = _client({}, [])
    assert c.ask_batch([claim_q, _q("q2", "?")]) is None
    assert c.ask_batch([_q("q1", "?")]) is None


def test_s31_c4_review_cached_holder_packet_flows_the_chokepoint():
    """The review catch: CachedClient had NO ask_packet — a cached
    holder (the investigator's own client shape) raised AttributeError,
    and handing it the inner client would bypass the six-limit Budget on
    batched wire calls. The chokepoint's packet path routes every
    question through the cached, budgeted ask."""
    from capybase.decisions import CachedClient

    calls: list = []

    def transport(url, body, headers, timeout):
        calls.append(json.loads(body.decode("utf-8")))
        name = next(iter(body and json.loads(body.decode("utf-8"))
                         .get("questions", {})))
        return {"answers": {name: {"choice": "a"}}}

    inner = SystemOneClient(
        SystemOneConfig(base_url="http://d:1/v1", model="m",
                        retry_attempts=1), transport=transport)
    cached = CachedClient(inner)
    pkt = QuestionPacket(questions=[_q("q1", "first?"), _q("q2", "second?")])
    res = cached.ask_packet(pkt)                      # no AttributeError
    assert [o.ok for o in res.outcomes] == [True, True]
    assert cached.wire_calls == 2                     # the chokepoint saw both
    # the cache: a second identical packet spends NOTHING on the wire
    res2 = cached.ask_packet(pkt)
    assert [o.ok for o in res2.outcomes] == [True, True]
    assert cached.wire_calls == 2 and cached.cache_hits >= 2


# ---------------------------------------------------------------------------
# RR-F-15: the batch path bypassed the local guards (an unconfigured
# client reached the transport with a "/systemone" url — ValueError
# escaped), the stdlib transport built Request OUTSIDE its try, the
# promised combined-budget check did not exist, and the chokepoint's
# packet path hardcoded the session bucket with no budget enforcement.
# ---------------------------------------------------------------------------

def _rr_f15_stub(answers=("a", "a")):
    calls = []
    state = {"i": 0}

    def transport(url, body, headers, timeout):
        calls.append(url)
        a = answers[min(state["i"], len(answers) - 1)]
        state["i"] += 1
        return {"answers": {name: {"choice": a}
                            for name in _qnames(body)}}

    return transport, calls


def _qnames(body):
    import json as _j
    return list(_j.loads(body.decode("utf-8")).get("questions", {}))


def test_rr_f15_unconfigured_batch_returns_none_not_crash():
    """THE report's exact trace: base_url='' — ask_batch built
    url='/systemone', Request raised ValueError, and the
    except-TransportError missed it (pre-fix: CRASH)."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import DecisionQuestion, SystemOneClient

    client = SystemOneClient(  # base_url='' -> ready False
        SystemOneConfig(model="m"),
        transport=lambda *a: (_ for _ in ()).throw(AssertionError(
            "the transport must never be reached")))
    qs = [DecisionQuestion(text=f"q{i}", options=["a", "b"])
          for i in range(2)]
    assert client.ask_batch(qs) is None


def test_rr_f15_schemeless_url_fail_open_not_raise():
    """The transport leg alone: a scheme-less base_url (ready=True)
    — ask() returns the fail-open ERR_TRANSPORT outcome, never a
    raised ValueError (pre-fix: Request's ValueError escaped _ask)."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import (
        ERR_TRANSPORT, DecisionQuestion, SystemOneClient, stdlib_transport)

    client = SystemOneClient(
        SystemOneConfig(base_url="noscheme-host/v1", model="m"),
        transport=stdlib_transport)
    out = client.ask(DecisionQuestion(text="q", options=["a", "b"]))
    assert out.ok is False and out.error == ERR_TRANSPORT


def test_rr_f15_guard_violating_member_never_reaches_the_wire():
    """An empty-options question in a batch: the batch falls back
    (None) and the transport is NEVER called (pre-fix the wire body
    was built and sent)."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import DecisionQuestion, SystemOneClient

    transport, calls = _rr_f15_stub()
    client = SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m"),
        transport=transport)
    qs = [DecisionQuestion(text="ok", options=["a", "b"]),
          DecisionQuestion(text="bad", options=[])]
    assert client.ask_batch(qs) is None
    assert calls == []


def test_rr_f15_combined_batch_budget_promise_now_real():
    """The docstring's UNIMPLEMENTED promise: each member under
    max_packet_chars does not bound the UNION — an oversize batch
    declines to the fallback, transport never called (pre-fix: sent)."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import DecisionQuestion, SystemOneClient

    transport, calls = _rr_f15_stub()
    client = SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m",
                        max_packet_chars=400),
        transport=transport)
    # RR20-53 EVOLVED: the UNION's bound is the PACKET TOTAL (24k),
    # not the per-question config — the old fixture's ~800-byte batch
    # bound to the per-question knob; the law (oversize union declines,
    # transport never called) now rides a union that genuinely
    # exceeds the packet total while each member stays under
    # max_packet_chars.
    from capybase.decisions import DEFAULT_MAX_PACKET_TOTAL_CHARS
    ctx = [f"{i}: " + "x" * 3990 for i in range(6)]  # 6 DISTINCT lines
    qs = [DecisionQuestion(text="q" + "y" * 60, options=["a", "b"],
                           context=ctx) for _ in range(2)]
    # the union: two questions sharing ~24k of context + envelopes
    assert client.ask_batch(qs) is None
    assert calls == []
    # and a UNION UNDER the packet total with the same per-question
    # knob (400) now BATCHES (pre-RR20-53: refused by the wrong bound)
    ctx_small = ["x" * 60 for _ in range(6)]
    qs_small = [DecisionQuestion(text="q" + "y" * 60, options=["a", "b"],
                                 context=ctx_small) for _ in range(2)]
    assert client.ask_batch(qs_small) is not None


def test_rr_f15_chokepoint_packet_budget_and_unit_key():
    """The chokepoint's packet path: the budget is ENFORCED (q1
    wire-attempted, q2 abstained locally with zero wire) and the
    unit_key ROUTES (a per-unit limit refuses q2 while the session
    bucket stays generous — the hardcoded 'session' charged
    everything to the shared pool)."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import (
        CachedClient, DecisionQuestion, QuestionPacket, SystemOneClient)

    transport, calls = _rr_f15_stub()
    inner = SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m",
                        budget_questions_per_unit=1,
                        budget_questions_per_session=100),
        transport=transport)
    cc = CachedClient(inner)
    qs = [DecisionQuestion(text=f"q{i}", options=["a", "b"],
                           key=f"k{i}") for i in range(2)]
    res = cc.ask_packet(QuestionPacket(
        questions=qs, max_total_chars=10_000), unit_key="u1")
    assert [o.ok for o in res.outcomes] == [True, False]
    assert res.outcomes[1].error.startswith("budget:")
    assert len(calls) == 1        # q2 refused BEFORE the wire
    # the packet-budget law: a tiny max_total_chars abstains q2 with
    # the dedicated error, zero wire
    cc2 = CachedClient(SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m",
                        budget_questions_per_unit=100),
        transport=_rr_f15_stub()[0]))
    res2 = cc2.ask_packet(QuestionPacket(
        questions=qs, max_total_chars=qs[0].packet_chars() + 1))
    assert res2.outcomes[0].ok is True
    assert res2.outcomes[1].error == "packet_budget_exhausted"


def test_rr_n28_cached_hits_spend_no_packet_budget():
    """RR-N-28: the packet charge keyed on out.attempts — but a cache
    hit returns the original outcome VERBATIM (M15-8's law), and it
    still carries the original ask's attempts >= 1: every cached
    answer was charged against max_total_chars, the cache gave zero
    budget relief, and a replayed packet reserved budget for
    questions that spend nothing. The charge now keys on the
    wire_calls delta — a cached q1 spends nothing, leaving the tight
    packet room for the FRESH q3 (pre-fix q3 abstained with
    packet_budget_exhausted)."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import (
        CachedClient, DecisionQuestion, QuestionPacket, SystemOneClient)

    transport, calls = _rr_f15_stub()
    cc = CachedClient(SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m",
                        budget_questions_per_unit=100),
        transport=transport))
    q1 = DecisionQuestion(text="warm me", options=["a", "b"], key="k1")
    q3 = DecisionQuestion(text="fresh one", options=["a", "b"], key="k3")
    # warm the cache: q1 answered once on the wire
    cc.ask_packet(QuestionPacket(questions=[q1], max_total_chars=10_000))
    assert len(calls) == 1
    tight = q3.packet_chars() + q1.packet_chars() - 1
    res = cc.ask_packet(QuestionPacket(questions=[q1, q3],
                                       max_total_chars=tight))
    assert res.outcomes[0].ok is True          # the cached hit
    assert res.outcomes[1].ok is True          # q3 reached the wire
    assert len(calls) == 2
    assert cc.cache_hits >= 1


def test_rr_n34_guard_violator_no_longer_aborts_the_batch():
    """RR-N-34: ask_packet's pre-filter ran only the SIZE guard — a
    guard-violating question (17 options > the cap) stayed sendable,
    ask_batch's own guard loop returned None for the WHOLE batch, and
    every valid question paid its own sequential round-trip. Both
    guards run now (in _ask's order): the violator is refused locally
    with its precise reason and the clean question rides ONE batch
    call (pre-fix: two wire calls)."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import DecisionQuestion, QuestionPacket
    from capybase.decisions import SystemOneClient

    transport, calls = _rr_f15_stub()
    c = SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m",
                        retry_attempts=1), transport=transport)
    q1 = DecisionQuestion(text="fine?", options=["a", "b"], key="k1")
    q2 = DecisionQuestion(
        text="too many", options=[f"o{i}" for i in range(17)],
        key="k2")
    res = c.ask_packet(QuestionPacket(questions=[q1, q2]))
    assert len(calls) == 1, "the clean question rides ONE batch call"
    assert [o.ok for o in res.outcomes] == [True, False]
    assert res.outcomes[1].error == "too_many_options"
    assert res.outcomes[1].attempts == 0      # never touched the wire


def test_rr_n34_fully_refused_packet_keeps_precise_errors():
    """RR-N-34's leg 3: with every question locally refused, the old
    flow fell through to the sequential loop, whose char-budget
    pre-check fired FIRST and reported packet_budget_exhausted — the
    WRONG class (the question's own guard reason was already known).
    The all-refused short-circuit returns the compiled refusals: the
    precise reason per question, zero wire."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import DecisionQuestion, QuestionPacket
    from capybase.decisions import SystemOneClient

    transport, calls = _rr_f15_stub()
    c = SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m",
                        retry_attempts=1), transport=transport)
    qs = [DecisionQuestion(
        text=f"over {i}", options=[f"o{j}" for j in range(17)],
        key=f"k{i}") for i in range(2)]
    res = c.ask_packet(QuestionPacket(questions=qs, max_total_chars=1))
    assert calls == []                          # zero wire
    assert [o.error for o in res.outcomes] == \
        ["too_many_options", "too_many_options"]
    assert all(o.attempts == 0 for o in res.outcomes)


def test_rr4_23_local_refusal_is_not_a_wire_call():
    """RR4-23 (fails pre-fix): the inner client's LOCAL guards (empty
    options, bounds, kind, size) refuse without touching transport —
    attempts is 0 exactly there, >= 1 on every wire event. Pre-fix the
    cached holder counted the refusal as a wire call AND ticked the
    ask-wall budget; ask_packet charges on the wire_calls delta, so a
    guard-refused question CONSUMED packet budget it never used and
    starved the next question (the report's failure mode). A real wire
    ask still counts."""
    from capybase.config import SystemOneConfig
    from capybase.decisions import (
        CachedClient, DecisionQuestion, QuestionPacket, SystemOneClient)

    transport, calls = _rr_f15_stub()
    cc = CachedClient(SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m",
                        budget_questions_per_unit=100),
        transport=transport))
    bad = DecisionQuestion(text="no options", options=[], key="bad")
    good = DecisionQuestion(text="real one", options=["a", "b"], key="good")

    # the local refusal: not a wire call, not a tick, no transport hit
    out = cc.ask(bad)
    assert out.error == "empty_options"
    assert len(calls) == 0, "a local refusal never reaches transport"
    assert cc.wire_calls == 0, "a local refusal is not a wire call"

    # the real ask still counts exactly once
    cc.ask(good)
    assert len(calls) == 1 and cc.wire_calls == 1

    # THE PACKET VICTIM: budget sized for the good question only —
    # pre-fix the refused question's phantom charge starved it
    cc2 = CachedClient(SystemOneClient(
        SystemOneConfig(base_url="http://x/v1", model="m",
                        budget_questions_per_unit=100),
        transport=_rr_f15_stub()[0]))
    tight = good.packet_chars()
    res = cc2.ask_packet(QuestionPacket(
        questions=[bad, good], max_total_chars=tight))
    assert res.outcomes[0].error == "empty_options"
    assert res.outcomes[1].ok is True, (
        f"the refusal must not eat the packet budget; "
        f"got {res.outcomes[1].error}")
