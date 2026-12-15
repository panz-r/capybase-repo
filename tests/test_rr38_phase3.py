"""Round 38 (REVIEW-REPORT-26) Phase 3 pins — the journal/line-space
family (part 1: the simple axis fixes).

RR38-07: _diff_touches_symbol scanned the patch on splitlines'
extended axis — a changed line carrying the region's symbol after a
form feed read as no-touch, and the trusted ("diff", False) verdict
skipped the future-apply probe (the asymmetric-miss doctrine's own
direction).

RR38-08 (via RF-748): the harvest fold's hand journal scanner split
on splitlines' axis — an event whose payload carried a raw U+2028
(the canonical writer's own emission) tore into unparseable
fragments and vanished from the honest-partition report; the fold
now projects from iter_journal_events, the EF-M one-reader law.

RR38-09: the training fold's canonical sort compared the RAW seq its
own RR23-34 fallback deliberately kept non-int — one version-skew
string seq crashed every consumer (policy_v1, policy_replay,
harvest_metrics, harvest_freeze).

RR38-33 (the census leg): the SA funnel's unreadable census counted
non-empty lines on splitlines' axis — a U+2028-carrying event was
recovered by the physical reader but still miscounted as corruption.
"""
import json
import tempfile
from pathlib import Path
from types import SimpleNamespace

_SEP = chr(0x2028)   # the canonical journal writer emits this RAW


def test_rr38_07_diff_symbol_scan_on_physical_axis():
    """Red pre-fix: the form feed tore the changed line — the
    symbol-bearing tail had no +/- prefix and the rescue read
    no-touch."""
    from capybase.history import HistoryQueryService

    class GitStub:
        def __init__(self, patch: str):
            self._patch = patch

        def _run_raw(self, args):
            return self._patch.encode("utf-8")

    def _touches(patch: str, name: str) -> bool:
        svc = SimpleNamespace(_git=GitStub(patch))
        commit = SimpleNamespace(parent_oid="p", oid="c")
        key = SimpleNamespace(name=name, path="src/x.rs")
        return HistoryQueryService._diff_touches_symbol(
            svc, commit, key)

    torn = ("diff --git a/x b/x\n"
            "@@ -1 +1 @@\n"
            "+result = compute()\x0cfoo_helper(result)\n")
    assert _touches(torn, "foo_helper") is True   # pre-fix: False
    clean = ("diff --git a/x b/x\n"
             "@@ -1 +1 @@\n"
             "+result = foo_helper(result)\n")
    assert _touches(clean, "foo_helper") is True  # control


def test_rr38_08_harvest_scan_projects_from_the_one_reader():
    """Red pre-fix: the payload's raw U+2028 (pydantic's own writer
    emission) tore the event line on splitlines' axis — both
    fragments failed json.loads, unreadable inflated by 2, and the
    evidence event vanished from the fold."""
    from capybase.harvest_metrics import _scan_events
    with tempfile.TemporaryDirectory() as td:
        sess = Path(td) / "sess1"
        sess.mkdir()
        lines = [
            {"event_type": "evidence_observed", "session_id": "s1",
             "seq": 1, "payload": {"note": "before" + _SEP + "after"}},
            {"event_type": "mechanism_attempt", "session_id": "s1",
             "seq": 2, "payload": {"mechanism": "splice"}},
        ]
        # the canonical writer emits U+2028 RAW (ensure_ascii=False)
        body = "\n".join(json.dumps(e, ensure_ascii=False)
                         for e in lines) + "\n"
        assert _SEP in body                    # raw separator on disk
        (sess / "journal.jsonl").write_text(body, encoding="utf-8")
        events, unreadable = _scan_events([td])
        assert unreadable == 0                      # pre-fix: 2
        assert {e["event_type"] for e in events} == \
            {"evidence_observed", "mechanism_attempt"}


def test_rr38_09_routing_sort_coerces_non_int_seq():
    """Red pre-fix: the RR23-34 fallback deliberately KEEPS an
    unkeyable row with its raw seq — a version-skew string seq then
    hit '<' between str and int and crashed the fold out of every
    consumer (train_snapshot, policy-replay, harvest freeze)."""
    from capybase.routing_dataset import fold_routing_dataset
    with tempfile.TemporaryDirectory() as td:
        sess = Path(td) / "sess1"
        sess.mkdir()
        lines = [
            {"event_type": "mechanism_attempt", "session_id": "s",
             "seq": "3", "payload": {"mechanism": "m",
                                     "fingerprint": "f1"}},
            {"event_type": "mechanism_attempt", "session_id": "s",
             "payload": {"mechanism": "m", "fingerprint": "f2"}},
        ]
        (sess / "journal.jsonl").write_text(
            "\n".join(json.dumps(e) for e in lines) + "\n",
            encoding="utf-8")
        ds = fold_routing_dataset([td])             # pre-fix: TypeError
        assert len(ds["rows"]) == 2
        assert ds["unreadable"] == 0


def test_rr38_33_census_counts_on_physical_axis():
    """Red pre-fix (the PARTIAL leg — the event-vaporization leg was
    fixed by RR37-24's reader sweep): a shadow event carrying U+2028
    was RECOVERED by the physical reader but the _nonempty census
    still counted the torn fragments, inflating unreadable."""
    from capybase.semantic_enforcement import shadow_rows_from_roots
    with tempfile.TemporaryDirectory() as td:
        sess = Path(td) / "j"
        sess.mkdir()
        good = {"subject": "step-1", "normal_accepted": True,
                "would_accept": True, "would_reject": False,
                "silent_wrong_merge": False, "levels_run": [1]}
        carry = dict(good, subject="step-2" + _SEP)
        lines = [
            {"event_type": "semantic_assurance_shadow",
             "session_id": "s1", "seq": 1, "payload": good},
            {"event_type": "semantic_assurance_shadow",
             "session_id": "s1", "seq": 2, "payload": carry},
        ]
        body = "\n".join(json.dumps(e, ensure_ascii=False)
                         for e in lines) + "\n"
        (sess / "journal.jsonl").write_text(body, encoding="utf-8")
        rows, unreadable = shadow_rows_from_roots([td])
        assert len(rows) == 2
        assert unreadable == 0                       # pre-fix: 1


def test_rr38_15_walk_knows_the_mixed_readings_hash_comments():
    """Red pre-fix: the walk's hash leg was `not slash` — under the
    both-styles reading (then reached through a language, now the
    masker's own) every `#` comment was INVISIBLE to the collectors,
    and the `//` inside the URL of a `#` comment opened a PHANTOM
    slash comment mid-prose (the wrapper already knew both laws;
    RF-751's one table lands them for both paths)."""
    from capybase.adapters.string_lexer import (
        MIXED_LINE_COMMENTS, blank_strings_and_comments,
        enumerate_comment_spans)
    text = "# see https://example.com/x\ny;\n"
    spans = enumerate_comment_spans(text, MIXED_LINE_COMMENTS)
    assert len(spans) == 1                        # pre-fix: zero hash
    #                                              spans + one PHANTOM
    assert spans[0][0] == 0 and spans[0][1] == 27
    assert spans[0][2].startswith("# see")
    masked = blank_strings_and_comments(text, MIXED_LINE_COMMENTS)
    assert masked == " " * 27 + "\ny;\n"        # the two views agree
    # Control: python (Family B) keeps its hash leg, no slash leg.
    py = "# note\nx = 1 // not a comment in py\n"
    assert enumerate_comment_spans(py, "python") == [(0, 6, "# note")]
    assert enumerate_comment_spans(py, None) == [(0, 6, "# note")]


def test_rr38_16_walk_knows_c_line_continuation():
    """Red pre-fix: the walk closed a line comment at EVERY newline —
    a `\\`-continued `//` comment was TWO spans in the ledger view
    while the blanker's mask blanked BOTH lines (the views disagreed
    about the same text; braces inside the continued half leaked into
    every collector riding the walk)."""
    from capybase.adapters.string_lexer import (
        blank_strings_and_comments, enumerate_comment_spans)
    text = "// a { \\\nstill b // c\n"
    spans = enumerate_comment_spans(text, "c")
    assert len(spans) == 1                       # pre-fix: two spans
    assert spans[0][0] == 0 and spans[0][1] == 21   # to the 2nd \n
    masked = blank_strings_and_comments(text, "c")
    assert masked == " " * 8 + "\n" + " " * 12 + "\n"  # views agree
    # Control: Rust is Family A WITHOUT the splice — two spans.
    rs = enumerate_comment_spans(text, "rust")
    assert len(rs) == 2


def test_rr38_21_keyed_subtree_keeps_the_files_eol():
    """Red pre-fix: _extract_item_subtree split the other side with
    bare splitlines and rejoined with "\\n" — a CRLF file's
    transplanted method shipped ALL-LF (a whole-subtree byte rewrite
    certified APPLIED by a local_validity that is literally True)."""
    from capybase.change_accounting import (
        BranchObligation, classify_channel)
    from capybase.import_union import STATUS_APPLIED
    from capybase.keyed_item_union import (
        _extract_item_subtree, propose_keyed_item_union)
    line = "    fn decode(&self, data: &[u8]) {"
    ob = BranchObligation(
        line=line, status="MISSING",
        side="replayed", operation="added", exclusive=False)
    resolved = ("impl Client {\r\n    fn encode(&self) -> Vec<u8> {\r\n"
                "        vec![]\r\n    }\r\n}\r\n")
    other = ("impl Client {\r\n    fn encode(&self) -> Vec<u8> {\r\n"
             "        vec![]\r\n    }\r\n\r\n"
             "    fn decode(&self, data: &[u8]) {\r\n"
             "        // decode\r\n    }\r\n}\r\n")
    sub = _extract_item_subtree(other, line)
    assert sub is not None
    assert sub.count("\r\n") == sub.count("\n")   # pre-fix: all-LF
    r = propose_keyed_item_union(resolved, [ob], other_side_text=other)
    assert r.status == STATUS_APPLIED
    assert "fn decode" in r.text
    assert r.text.count("\r\n") == r.text.count("\n")  # no LF minted
