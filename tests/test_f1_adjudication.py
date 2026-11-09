"""RR25-24: the F1 tier-2 adjudication prompt/parser —
content-complete diffs and a ballot scan that survives
schema echoes.
"""



def test_rr25_24_content_lines_headers_and_ballot_scan():
    """RR25-24 (probes verbatim: _changed_regions dropped changed
    code — a removed '--x' diffs to '---x' and startswith('---')
    deleted it (SQL comments, CLI flags, YAML separators, C
    decrements all vanish); the truncated prompt's hunk collector
    starts at the first @@ and silently stripped the
    '--- CURRENT/+++ REPLAYED' header so the model never learned
    which sign names which side; a schema echo '{"decision":
    null}' before the real ballot ended the scan and returned
    None; NaN confidence propagated as nan (escaping every
    threshold comparison); 'not current, choose replayed'
    ABSTAINED instead of taking the plain replayed). Content
    lines ride, the header rides the truncated form, the scan
    continues past non-resolving dicts, negation is judged per
    clause, and confidence is finite and clamped."""
    from capybase.f1_adjudication import (
        _changed_regions, f1_tier2_prompt, parse_f1_tier2_response)

    regions = _changed_regions("a = 1\n--x\n", "a = 1\n++x\n",
                               "CURRENT")
    assert "---x" in regions and "+++x" in regions

    big_cur = "\n".join(f"cur line {i} {'x' * 80}"
                        for i in range(200))
    big_rep = "\n".join(f"rep line {i} {'y' * 80}"
                        for i in range(200))
    prompt = f1_tier2_prompt("f.py", "base\n", big_cur, big_rep,
                             max_chars=1500)
    assert "--- CURRENT\n+++ REPLAYED" in prompt

    assert parse_f1_tier2_response(
        '{"decision": null} {"decision": "current", '
        '"confidence": 0.9, "reason": "ok"}') == \
        ("current", 0.9, "ok")
    assert parse_f1_tier2_response(
        '{"decision": "current", "confidence": 0.9, "reason": "a"} '
        '{"decision": null}') == ("current", 0.9, "a")
    assert parse_f1_tier2_response(
        '{"decision": "current", "confidence": "NaN", '
        '"reason": "ok"}') == ("current", 0.0, "ok")
    # MOVED LAW (RR42-14): this seat pinned the CLAMP-UP ("95" -> 1.0)
    # under "95.0 is a percentage — clamps into [0,1]" — carried to the
    # out-of-range law: the live caller AUTHORIZES a wholesale side pick
    # at conf >= 0.70, so a percentage-form 60/95 is a UNIT ERROR that
    # reads neutral 0.0, never maximal.
    assert parse_f1_tier2_response(
        '{"decision": "weave", "confidence": 95, "reason": "p"}') \
        == ("weave", 0.0, "p")
    assert parse_f1_tier2_response(
        '{"decision": "not current, choose replayed", '
        '"confidence": 0.9, "reason": "ok"}') == \
        ("replayed", 0.9, "ok")
    # negation inside the same clause still abstains (the
    # RR22-08 law survives)
    assert parse_f1_tier2_response(
        '{"decision": "not current", "confidence": 0.9, '
        '"reason": "x"}') is None
    assert parse_f1_tier2_response("no json here") is None
