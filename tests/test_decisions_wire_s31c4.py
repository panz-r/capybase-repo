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
