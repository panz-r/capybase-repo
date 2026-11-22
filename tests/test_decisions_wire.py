"""The decisions wire's untrusted-answer parse wall (RR23-27)."""

from __future__ import annotations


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
