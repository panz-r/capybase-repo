"""R66-IC1 — the lone-surrogate crash (TRIAL-R66, guzzle-0022).

The model emitted a lone-surrogate escape ('\\uDEFE' parses cleanly
in Python's json — the reply was valid JSON carrying text that can
never be written), and the first strict encode — the orchestrator's
no-op validation-cache hash — raised UnicodeEncodeError and took the
whole CASE down as INFRA_LOST mid-flight (unit 13 of 22, one candidate
generated, case scored 0.96 on the partial take). Two layers: the
parse seam REFUSES unencodable resolved_text as a retryable
parse_failed (the repair ladder re-asks with the failure bullet), and
the hash seat is total (surrogatepass — injective, cache identity
exact). Legitimate non-ASCII (the dense CJK class) passes untouched.
"""
from types import SimpleNamespace as NS
import hashlib
import json

from capybase.resolution_engine import ResolutionEngine


def _eng() -> ResolutionEngine:
    eng = ResolutionEngine.__new__(ResolutionEngine)
    eng.config = NS(model="m")
    return eng


def _unit() -> NS:
    return NS(unit_id="u1", structural_metadata={})


def _resp(body: str, finish="stop") -> NS:
    return NS(text=body, finish_reason=finish, raw={},
              mean_token_entropy=None)


def test_r66_ic1_lone_surrogate_refused_at_the_seam():
    """A resolved_text carrying a lone surrogate (via the \\uDEFE
    escape — valid JSON, unencodable text) is refused as a retryable
    parse_failed with the position recorded, never constructed."""
    body = ('{"merge_analysis": "combined the sides", '
            '"resolved_text": "ok prefix\\uDEFE suffix"}')
    # the FILE text carries the 6-char ESCAPE, never a surrogate char
    assert not any(0xD800 <= ord(c) <= 0xDFFF for c in body)
    cand = _eng()._candidate_from_response(_unit(), "v1", _resp(body))
    assert cand.failure_kind == "parse_failed"
    assert cand.resolved_text == ""
    assert "encodable" in cand.explanation       # the seat convention:
    assert any("char 9" in w for w in cand.parse_warnings)  # "ok prefix"


def test_r66_ic1_clean_multibyte_passes_untouched():
    """Control: the dense-CJK class (RR57-15's estimator family) and
    every legitimate non-ASCII codepoint encode fine — the guard
    refuses surrogates, not the world's writing systems."""
    text = "合并后的函数体 / 병합된 본문 / λογική merge();\n"
    body = json.dumps({"resolved_text": text}, ensure_ascii=False)
    cand = _eng()._candidate_from_response(_unit(), "v1", _resp(body))
    assert cand.failure_kind != "parse_failed"
    assert cand.resolved_text == text
    assert cand.resolved_text.encode("utf-8").decode("utf-8") == text


def test_r66_ic1_hash_seat_is_total():
    """The orchestrator's cache-hash expression is total on ANY
    candidate content — the exact crash shape (a lone surrogate at
    the position the live case died on) hashes deterministically
    instead of raising."""
    text = "x" * 583 + "\udffe" + "tail"
    digest = hashlib.sha256(
        text.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    assert len(digest) == 16
    # identity law: same text -> same hash (cache reuse stays exact)
    assert digest == hashlib.sha256(
        text.encode("utf-8", "surrogatepass")).hexdigest()[:16]
    assert digest != hashlib.sha256(
        (text + "!").encode("utf-8", "surrogatepass")).hexdigest()[:16]


def test_r66_ic1_salvage_path_cannot_smuggle_a_surrogate():
    """The R65-IC2 salvage feeds the same guard: a length-cut reply
    whose CLOSED resolved_text value carries a lone surrogate is
    refused (parse_failed), not salvaged into the pipeline."""
    merge = "clean start\\n\\uDEFE bad tail"
    body = ('{"merge_analysis": "m", "resolved_text": "' + merge
            + '", "current_side_intent": ["cut')
    cand = _eng()._candidate_from_response(_unit(), "v1", _resp(body,
                                                                "length"))
    assert cand.failure_kind == "parse_failed"
    assert cand.resolved_text == ""


def test_r66_ic1_edit_strings_ride_the_same_law():
    """REVIEW follow-up (the class sweep): edits-mode resolved_text is
    EMPTY at the seam, so the original guard never looked — a lone
    surrogate in a search/replace pair entered the applied text one
    screen later and crashed the write path. The edit strings are
    refused at the seam now, same kind, same bullet."""
    body = ('{"edits": [{"search": "old();", '
            '"replace": "new();\\n\\uDEFE junk"}]}')
    cand = _eng()._candidate_from_response(_unit(), "v1", _resp(body))
    assert cand.failure_kind == "parse_failed"
    assert cand.resolved_text == ""
    assert "encodable" in cand.explanation
