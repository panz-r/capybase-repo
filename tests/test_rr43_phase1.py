"""Round 43 REVIEW-REPORT-31 pins — phase 1 (P0a: RR43-34/RF-899 and
RR43-35/RF-900). Each pin is RED at HEAD ca143056 (stash-verified) and
green after."""

from __future__ import annotations

import json as _json
import subprocess as _sp
from pathlib import Path


# ---------------------------------------------------------------------------
# RR43-34 (RF-899) — the cargo JSONL reader tears on U+2028
# ---------------------------------------------------------------------------

def _u2028_error_line() -> str:
    """The reviewer's drive shape: a real compiler-message whose span
    text carries a raw U+2028 (cargo/serde_json does NOT escape it —
    the character rides the stream verbatim)."""
    return _json.dumps({
        "reason": "compiler-message",
        "message": {
            "level": "error",
            "message": "mismatched types: expected `String`, found integer",
            "code": {"code": "E0308"},
            "spans": [{
                "file_name": "src/lib.rs", "is_primary": True,
                "line_start": 3, "column_start": 14,
                "text": "let x\u2028: String = 42;",
            }],
        },
    }, ensure_ascii=False)


def _spanless_note() -> str:
    return _json.dumps({
        "reason": "compiler-message",
        "message": {"level": "failure-note",
                    "message": "aborting due to previous error",
                    "spans": []},
    })


def test_rr43_34_u2028_line_parses_whole():
    """The reader law at its verdict-gate seat: the reader splits on
    "\n" ONLY. splitlines() also tears at U+2028 — cargo emits it RAW
    inside JSON strings (the source line in spans[].text) — so at HEAD
    the error's own line became unparseable fragments, diags read clean
    of errors, and the candidate sailed the syntax gate."""
    from capybase.adapters.lsp import _parse_cargo_messages

    stdout = _u2028_error_line() + "\n"
    diags, torn = _parse_cargo_messages(stdout, "src/lib.rs")
    assert torn == 0
    assert [d.message for d in diags] == [
        "mismatched types: expected `String`, found integer"]
    assert diags[0].severity == "error"
    assert diags[0].code == "E0308"
    assert diags[0].line == 2  # 0-based from cargo's 1-based 3


def test_rr43_34_check_cargo_u2028_drive_fails_the_gate(
        tmp_path, monkeypatch):
    """End-to-end at the consumer seat (the reviewer's probe): the
    U+2028-carrying error + the surviving span-less failure-note under
    a non-zero exit. At HEAD the error line tore, the note parsed
    non-error, the stderr fallback (empty-diags only) never fired, and
    the gate computed syntax_passed: True. Now an error-severity
    diagnostic rides — the gate reads False."""
    from capybase.adapters import lsp

    def fake_run(argv, **kw):
        class _P:
            returncode = 101
            stdout = (_u2028_error_line() + "\n"
                      + _spanless_note() + "\n")
            stderr = ""
        return _P()

    monkeypatch.setattr(lsp, "_run_bounded",
                    lambda argv, **k: (fake_run(argv, **k), False))
    monkeypatch.setattr(lsp, "_resolve", lambda p: "/usr/bin/cargo")
    root = tmp_path / "crate"
    (root / "src").mkdir(parents=True)
    (root / "Cargo.toml").write_text("[package]\nname = 'x'\n")
    runner = lsp.RustAnalyzerRunner()
    d = runner._check_cargo("fn main() {}", "src/lib.rs", str(root))
    assert d.checked
    errs = [x for x in d.diagnostics if x.severity == "error"]
    assert errs, "the U+2028-torn error vanished — the gate read clean"
    assert "mismatched types" in errs[0].message


def test_rr43_34_torn_stream_is_a_named_refusal_not_clean(
        tmp_path, monkeypatch):
    """The belt for streams that STILL tear under "\n" (a killed
    mid-write tail, a truncated final line): torn fragments + a
    non-zero exit + no error-severity diagnostic is a NAMED refusal —
    "verdict withheld", never success-by-default."""
    from capybase.adapters import lsp

    def fake_run(argv, **kw):
        class _P:
            returncode = 101
            # a truncated final line (the killed-mid-write shape)
            stdout = ('{"reason":"compiler-mess\n'  # torn mid-write
                      + _spanless_note() + "\n")
            stderr = ""
        return _P()

    monkeypatch.setattr(lsp, "_run_bounded",
                    lambda argv, **k: (fake_run(argv, **k), False))
    monkeypatch.setattr(lsp, "_resolve", lambda p: "/usr/bin/cargo")
    root = tmp_path / "crate"
    (root / "src").mkdir(parents=True)
    (root / "Cargo.toml").write_text("[package]\nname = 'x'\n")
    runner = lsp.RustAnalyzerRunner()
    d = runner._check_cargo("fn main() {}", "src/lib.rs", str(root))
    assert d.checked
    errs = [x for x in d.diagnostics if x.severity == "error"]
    assert errs and "cargo output torn" in errs[0].message


def test_rr43_34_exit_zero_with_stray_lines_still_reads_clean(
        tmp_path, monkeypatch):
    """The returncode gate: an exit-0 run whose stdout carries stray
    non-JSON lines (lock-wait text) is a PASS by cargo's own exit code
    — the torn belt never converts a successful run into a refusal."""
    from capybase.adapters import lsp

    def fake_run(argv, **kw):
        class _P:
            returncode = 0
            stdout = ("Blocking waiting for file lock\n"
                      + _spanless_note() + "\n")
            stderr = ""
        return _P()

    monkeypatch.setattr(lsp, "_run_bounded",
                    lambda argv, **k: (fake_run(argv, **k), False))
    monkeypatch.setattr(lsp, "_resolve", lambda p: "/usr/bin/cargo")
    root = tmp_path / "crate"
    (root / "src").mkdir(parents=True)
    (root / "Cargo.toml").write_text("[package]\nname = 'x'\n")
    runner = lsp.RustAnalyzerRunner()
    d = runner._check_cargo("fn main() {}", "src/lib.rs", str(root))
    assert d.checked
    assert not [x for x in d.diagnostics if x.severity == "error"]


def test_rr43_34_clippy_twin_gets_the_same_named_refusal(monkeypatch):
    """_run_clippy_at shared the parser with NO fallback at all — the
    report's "fallback-less twin". Same belt: torn + non-zero exit + no
    errors is a named clippy refusal."""
    from capybase.adapters import lsp

    def fake_run(argv, **kw):
        class _P:
            returncode = 101
            stdout = ('{"reason":"compiler-mess\n'  # torn mid-write
                      + _spanless_note() + "\n")
            stderr = ""
        return _P()

    monkeypatch.setattr(lsp, "_run_bounded",
                    lambda argv, **k: (fake_run(argv, **k), False))
    r = lsp._run_clippy_at("/usr/bin/cargo", "/tmp",
                           deny_warnings=False, timeout=30)
    assert r.checked
    errs = [x for x in r.diagnostics if x.severity == "error"]
    assert errs and "clippy output torn" in errs[0].message


# ---------------------------------------------------------------------------
# RR43-35 (RF-900) — the two harness journal readers gate the timeout
# grace with an all-or-nothing comprehension
# ---------------------------------------------------------------------------

def _load_harness():
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "lerw_rr43", Path(__file__).resolve().parent.parent
        / "scripts" / "live_eval_realworld.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["lerw_rr43"] = m
    spec.loader.exec_module(m)
    return m


def _accept_journal_text() -> str:
    return (
        '{"event_type":"session_started","session_id":"s1"}\n'
        '{"event_type":"candidate_accepted","session_id":"s1"}\n')


def test_rr43_35_torn_journal_still_reads_the_accept(tmp_path):
    """The grace gate: _engine_session_completed's all-or-nothing
    comprehension discarded the WHOLE journal on one torn line — an
    accepted case read False ("no completion signal"). One torn line
    (the worker-mid-write partial tail) now costs one event, never the
    journal — the accept rides."""
    m = _load_harness()
    jp = (tmp_path / "flights" / "mycase" / "att1" / "journal.jsonl")
    jp.parent.mkdir(parents=True)
    jp.write_text(_accept_journal_text()
                  + '{"event_type":"candidate_gene')  # torn tail
    assert m._engine_session_completed(str(tmp_path), "mycase") is True


def test_rr43_35_post_accept_activity_survives_a_torn_line(tmp_path):
    """The timeout-reason twin: the same comprehension in
    _post_accept_activity read "scoring" on a torn journal where MODEL
    activity followed the accept (the two-attempt live-root shape the
    report probed — the grace extended into a 61-call repair spin)."""
    m = _load_harness()
    jp = tmp_path / "journal.jsonl"
    jp.write_text(
        _accept_journal_text()
        + '{"event_type":"candidate_gene"\n'  # torn mid-write line
        + '{"event_type":"candidate_generated","session_id":"s1"}\n')
    assert m._post_accept_activity([jp]) == "repair"


def test_rr43_35_post_accept_activity_clean_journal_unchanged(tmp_path):
    """The control: a whole journal with only deterministic work after
    the accept still reads "scoring" — the tolerance changes nothing
    for the untorn class."""
    m = _load_harness()
    jp = tmp_path / "journal.jsonl"
    jp.write_text(
        _accept_journal_text()
        + '{"event_type":"cost_recorded","payload":{"model_calls":0}}\n')
    assert m._post_accept_activity([jp]) == "scoring"
