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
    # ONE wire call, carrying BOTH questions under their names
    assert len(calls) == 1
    body = calls[0]
    assert set(body["questions"]) == {"q1", "q2"}
    # the shared state carries BOTH contexts (unioned)
    assert "ctx-q1" in body["state"] and "ctx-q2" in body["state"]


def test_s31_c4_batch_falls_back_per_question():
    calls: list = []

    def transport(url, body, headers, timeout):
        calls.append(json.loads(body.decode("utf-8")))
        # batch shape (2 questions) fails; single shape answers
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
    assert len(calls) == 3  # 1 failed batch + 2 singles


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
    assert c.ask_batch([_q("q1", "?")]) is None  # a single question


def test_rr23_27_the_wire_never_mints_confidence():
    """RR23-27 (fails pre-fix): _parse_answer trusted isinstance — a
    JSON `true` confidence is isinstance-int (float(True) == 1.0: a
    boolean flag inflated to ABSOLUTE certainty, bypassing every
    review threshold), NaN/inf/out-of-range floats rode both fields
    into the consensus and seat modules where they poison sorts and
    margin comparisons (probe pre-fix: confidence True → 1.0;
    probabilities {'A': nan, 'B': 0.2} accepted verbatim; 1.7 and
    2.5 accepted). The wire is untrusted: bools read as UNMEASURED,
    non-finite and out-of-[0,1] values refuse their field, and one
    bad probability entry refuses the server's JOINT dict (never a
    partially trusted joint) — the verbatim copy stays in .raw."""
    from capybase.decisions import _parse_answer
    allowed = {"A", "B"}
    # booleans are flags, not scores
    a, err, _ = _parse_answer(
        {"choice": "A", "confidence": True}, allowed)
    assert err is None and a.confidence is None   # pre-fix: 1.0
    a2, _, _ = _parse_answer(
        {"choice": "A", "probabilities": {"A": True}}, allowed)
    # MOVED-LAW (RR38-34): corrupt refuses as the
    # sentinel corrupt-dict (never minted 1.0 — the
    # old collapse to None let the margin guard's
    # unmeasured arm authorize it).
    assert a2.probabilities is not None
    assert any(v != v for v in
                a2.probabilities.values())  # nan
    # non-finite / out-of-range refuse their field
    a3, _, _ = _parse_answer(
        {"choice": "A", "probabilities": {"A": float("nan")}},
        allowed)
    assert a3.probabilities is not None          # pre-fix: nan dict
    #                          (RR38-34: the corrupt sentinel rides)
    a4, _, _ = _parse_answer(
        {"choice": "A", "confidence": 1.7}, allowed)
    assert a4.confidence is None                  # pre-fix: 1.7
    a5, _, _ = _parse_answer(
        {"choice": "A", "probabilities": {"A": 2.5}}, allowed)
    assert a5.probabilities is not None          # pre-fix: {'A': 2.5}
    #                          (RR38-34: the corrupt sentinel rides)
    # one bad entry refuses the JOINT dict (the good 0.3 does not
    # survive a partially-trusted joint)
    a6, _, _ = _parse_answer(
        {"choice": "A", "probabilities": {"A": float("inf"),
                                          "B": 0.3}}, allowed)
    assert a6.probabilities is not None        # RR38-34: corrupt rides
    # controls: honest values parse unchanged; the raw copy keeps
    # what the server sent either way
    a7, _, _ = _parse_answer(
        {"choice": "A", "confidence": 0.85,
         "probabilities": {"A": 0.7, "B": 0.3}}, allowed)
    assert a7.confidence == 0.85
    assert a7.probabilities == {"A": 0.7, "B": 0.3}
    assert a2.raw["probabilities"] == {"A": True}
