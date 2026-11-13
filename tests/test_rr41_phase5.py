"""Round 41 batch 5 pins (REVIEW-REPORT-29 §14.9-14.16 — the scripts
tier's second half: RR41-27..34). Each pin is RED at HEAD 47544f55
(stash-verified) and green after.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def _load(name: str, rel: str):
    spec = importlib.util.spec_from_file_location(name, REPO / rel)
    m = importlib.util.module_from_spec(spec)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


def _drive(script: str, *args: str):
    return subprocess.run(
        [sys.executable, str(REPO / "scripts" / script), *args],
        capture_output=True, text=True)


# ---------------------------------------------------------------------------
# RR41-27 — the miner attributes the replayed commit by position
# ---------------------------------------------------------------------------

def test_rr41_27_clean_commit_does_not_desync_attribution(tmp_path):
    """step_index counted rebase STOPS, but git only stops on
    conflicts/empty-pauses — any cleanly-replayed commit consumed no
    iteration, and from the first clean commit on, every recorded
    replayed_commit_oid was the WRONG commit (a 2-commit branch with
    c1 clean recorded c1's oid for c2's conflict), silently wrong
    corpus metadata feeding the history features. Attribution rides
    REBASE_HEAD (the commit being replayed AT this stop); the stop
    -count form remains only as the honest degradation."""
    import os
    M = _load("mrs_rr41", "scripts/mine_rebase_scenarios.py")

    def g(*a, cwd):
        return subprocess.run(["git", *a], cwd=cwd,
                              capture_output=True, text=True)

    main = tmp_path / "main"
    main.mkdir()
    g("init", "-q", "-b", "main", cwd=main)
    g("config", "user.email", "t@t", cwd=main)
    g("config", "user.name", "t", cwd=main)
    (main / "A.txt").write_text("line1\n")
    (main / "B.txt").write_text("base B\n")
    g("add", ".", cwd=main)
    g("commit", "-qm", "c0", cwd=main)
    c0 = g("rev-parse", "HEAD", cwd=main).stdout.strip()
    # upstream edits A
    (main / "A.txt").write_text("upstream A\n")
    g("commit", "-qam", "up", cwd=main)
    up = g("rev-parse", "HEAD", cwd=main).stdout.strip()
    # source branch: c1 CLEAN (touches B), c2 CONFLICTS on A
    g("checkout", "-q", "-b", "src", c0, cwd=main)
    (main / "B.txt").write_text("c1 clean touch\n")
    g("commit", "-qam", "c1", cwd=main)
    c1 = g("rev-parse", "HEAD", cwd=main).stdout.strip()
    (main / "A.txt").write_text("source A\n")
    g("commit", "-qam", "c2", cwd=main)
    c2 = g("rev-parse", "HEAD", cwd=main).stdout.strip()
    wt = tmp_path / "wt"
    g("worktree", "add", "--detach", str(wt), up, cwd=main)
    g("rebase", "--onto", up, c0, c2, cwd=wt)
    steps = M._capture_conflict_steps(
        wt, [{"oid": c1, "subject": "c1"}, {"oid": c2, "subject": "c2"}])
    assert steps, "control: the rebase stops on A's conflict"
    assert steps[0].replayed_commit_oid == c2, \
        [s.replayed_commit_oid[:8] for s in steps]


# ---------------------------------------------------------------------------
# RR41-28 — diff3 failures name themselves
# ---------------------------------------------------------------------------

def test_rr41_28_diff3_failure_is_counted_not_swallowed():
    """Any diff3 failure (decode/encode/timeout, non-(0,1) exit)
    zeroed diff3_hunks and the case contributed ZERO units with no
    per-case flag — a silent population shrink of a routing-census
    instrument (a rule-frequency shift could read as a resolver change
    that was actually a population change). The runner reads
    bytes+replace (a lone surrogate in a side no longer crashes the
    temp write), and the swallow names itself."""
    S = _load("ssc_rr41", "scripts/structural_sweep_cpp.py")
    case = {"id": "sur1",
            "marker_original": "<<<<<<<\na\n=======\nb\n>>>>>>>\n",
            "conflict_path": "x.cpp", "base": "line\n",
            "current": "a\n\udcff\n", "replayed": "b\n"}
    why: list[str] = []
    units = S._build_units(case, use_diff3=True, fail_reason=why)
    assert len(units) == 1 and why == [], (len(units), why)
    # a GENUINE diff3 failure: zero units, the failure named
    import unittest.mock as mock
    with mock.patch.object(S, "_diff3_refine",
                           side_effect=RuntimeError("boom")):
        why2: list[str] = []
        units2 = S._build_units(case, use_diff3=True,
                                fail_reason=why2)
    assert units2 == []
    assert why2 == ["RuntimeError: boom"], why2
    src = (REPO / "scripts/structural_sweep_cpp.py").read_text()
    assert "cases_diff3_failed" in src    # the census reports both pops


# ---------------------------------------------------------------------------
# RR41-29 — the eight scripts journal readers ride the shared axis
# ---------------------------------------------------------------------------

def _torn_journal(d: Path) -> Path:
    jp = d / "journal.jsonl"
    jp.write_text("".join(
        json.dumps(e, ensure_ascii=False) + "\n" for e in [
            {"event_type": "session_started", "seq": 1, "payload": {}},
            {"event_type": "causal_validation", "seq": 2,
             "payload": {"path": "conf\u2028lict.py"}},
            {"event_type": "tests_finished", "seq": 3, "payload": {}}]),
        encoding="utf-8")
    return jp


def test_rr41_29_torn_path_event_survives_every_reader(tmp_path):
    """Eight scripts readers rode splitlines() while the canonical
    pydantic writer emits U+2028 raw inside payload strings — the
    middle event tore into an unreadable + a bogus one (the funnel
    lost events, the corpus miner's rung vanished). All eight ride the
    shared journal_lines reader now (RF-862)."""
    import tempfile
    A = _load("af_rr41", "scripts/attribution_funnel.py")
    d = Path(tempfile.mkdtemp())
    _torn_journal(d)
    evs = A._load_journal(d)
    assert len(evs) == 3, evs
    assert any(e.get("payload", {}).get("path") == "conf\u2028lict.py"
               for e in evs), [e.get("payload") for e in evs]
    # the export-testdata reader
    E = _load("est_rr41", "scripts/export-session-testdata.py")
    jp = d / "journal.jsonl"
    assert len(E._read_jsonl(jp)) == 3
    # no script writes its own line axis over a journal anymore
    for rel in ("scripts/harvest_analysis.py",
                "scripts/attribution_funnel.py",
                "scripts/micro_repair_corpus.py",
                "scripts/export-session-testdata.py",
                "scripts/replay_preservation.py",
                "scripts/build_probe_census.py",
                "scripts/arm_accuracy_census.py",
                "scripts/extract_golden_path.py"):
        src = (REPO / rel).read_text()
        assert "journal_lines(" in src, rel
        if rel == "scripts/build_probe_census.py":
            # RR50 (the register's census pin, the two-line cheap
            # follow-up the RR48 Phase-0 commit reasoned about): the
            # RR48-01 NameError law — main's population print read
            # _census_case's local; the count must ride the returned
            # dict and main must sum the rows (either half regressing
            # is the bricked-tool disease)
            assert '"malformed_events": _malformed_events' in src, (
                "the malformed count fell out of _census_case's dict")
            assert "_malformed = sum(" in src, (
                "main's population line reads an out-of-scope local")
        # RR42-23: the splitlines axis is gone from the FILE reads —
        # tightened from the defused whole-file check (`... or True`, the
        # suite's second): `.splitlines()` stays legal on prose (a
        # __doc__, a stored prompt), never on a read's text, direct or
        # through a variable assigned from one
        assert _file_read_splitlines(src) == [], rel
    # the sweep law is load-bearing: a planted journal read fails it
    planted = ("def f(jp):\n    text = jp.read_text(encoding='utf-8')\n"
               "    for line in text.splitlines():\n        pass\n")
    assert _file_read_splitlines(planted) == [
        "for line in text.splitlines():"]
    assert _file_read_splitlines(
        "for ln in Path(p).read_text().splitlines(): pass\n")
    assert _file_read_splitlines(
        "ap = Parser(description=__doc__.splitlines()[0])\n") == []


_FILE_READ = r"(?:read_text\(|\.read\(\)|read_journal_text\(|read_bytes\()"


def _file_read_splitlines(src: str) -> list[str]:
    """RR42-23: the `.splitlines()` calls whose receiver is a FILE READ —
    `x.read_text().splitlines()` directly, or `name.splitlines()` where
    `name` is assigned from a read anywhere in the source."""
    import re
    read_vars = set(re.findall(rf"^\s*(\w+)\s*=.*{_FILE_READ}", src, re.M))
    hits = []
    for ln in src.split("\n"):
        if ".splitlines(" not in ln:
            continue
        if re.search(rf"{_FILE_READ}[^\n]*?\.splitlines\(", ln) or any(
                re.search(rf"\b{re.escape(v)}\s*\.splitlines\(", ln)
                for v in read_vars):
            hits.append(ln.strip())
    return hits


# ---------------------------------------------------------------------------
# RR41-30 — the freeze verify splits the corpus comparison
# ---------------------------------------------------------------------------

def test_rr41_30_journals_sha_drift_is_drift_not_growth():
    """The verify branch fired its 'corpus grew (expected)' message on
    ANY whole-dict inequality — a journals_sha-only change (an
    existing flight's journal rewritten post-freeze, case_dirs EQUAL)
    is the exact tamper the content-derived hash exists to catch, and
    it landed in the growth branch with an empty problems list and the
    false identity asserted. case_dirs growth is expected; every other
    corpus field moving is DRIFT."""
    H = _load("hf_rr41", "scripts/harvest_freeze.py")
    old = {"case_dirs": 5, "journals_sha": "aaa",
           "case_list_sha": "bbb"}
    drift, why = H._corpus_drift(old, dict(old, journals_sha="zzz"))
    assert drift and "journals_sha" in why, (drift, why)
    drift2, _ = H._corpus_drift(old, dict(old, case_dirs=3))
    assert drift2                      # the count FELL is drift too
    drift3, why3 = H._corpus_drift(old, dict(old, case_dirs=7))
    assert not drift3                  # growth stays expected
    assert not H._corpus_drift(old, dict(old))[0]


# ---------------------------------------------------------------------------
# RR41-31 — one trailing blank, not every trailing blank
# ---------------------------------------------------------------------------

def test_rr41_31_only_the_template_blank_is_dropped():
    """The section parser's while-loop stripped ALL trailing blanks
    while its own comment promised to preserve them (a side ending
    `a = 1\n\n\n` exported as `a = 1` — the significant blank lost to
    the extracted corpus). At most ONE pop: the template's own
    trailing blank."""
    E = _load("est_rr41b", "scripts/export-session-testdata.py")
    text = (f"{E._HEADER_CURRENT}\na = 1\n\n\n"
            f"{E._HEADER_REPLAYED}\nb = 2\n\n"
            f"{E._HEADER_BASE}\nc = 3\n\n"
            f"{E._HEADER_CONTEXT}\nctx\n")
    p = E.parse_resolve_prompt(text)
    assert p.current == "a = 1\n", repr(p.current)
    # the single-blank template shape still drops exactly one
    assert p.replayed == "b = 2", repr(p.replayed)


# ---------------------------------------------------------------------------
# RR41-32 — a verdict-less layer row never clobbers
# ---------------------------------------------------------------------------

def test_rr41_32_null_verdict_layer_keeps_the_measured_verdict(tmp_path):
    """`rows[r["id"]] = r` was unconditional: a verdict-less layer row
    (a failed re-run is a real shape) erased the base row's measured
    verdict, wrote the poisoned table to disk, and only THEN crashed
    the census sort on the None key. The layer row updates nothing
    measurable now (counted, named), and the census sorts defensively."""
    base = tmp_path / "base.json"
    base.write_text(json.dumps([
        {"id": "caseA", "verdict": "PASS"},
        {"id": "caseB", "verdict": "ESCALATE"}]))
    layer = tmp_path / "layer.json"
    layer.write_text(json.dumps(
        [{"id": "caseA", "verdict": None, "note": "failed re-run"}]))
    out = tmp_path / "merged.json"
    r = _drive("merge_harvest_tables.py", "--base", str(base),
               "--layer", str(layer), "--out", str(out))
    assert r.returncode == 0, r.stderr[-200:]
    assert "verdict-less layer rows skipped: 1" in r.stdout
    merged = {m["id"]: m for m in json.loads(out.read_text())}
    assert merged["caseA"]["verdict"] == "PASS"


# ---------------------------------------------------------------------------
# RR41-33 — absence is never maximum confidence; no fabricated pairs
# ---------------------------------------------------------------------------

def test_rr41_33_riskless_rows_skip_and_no_fabricated_pairs(tmp_path):
    """`confidence = 1.0 - (conf or 0.0)` — an absent/None risk_score
    read as the SAFEST possible row (1.0), sailing any
    --min-confidence gate; and a missing response artifact was replaced
    by a synthesized {'resolved_text': ..., 'explanation': 'merged'}
    indistinguishable from real model output. Absence is excluded
    (counted); a missing artifact skips the pair."""
    repo = tmp_path / "repo"
    sess = repo / ".rebase-agent" / "sessions" / "s1"
    (sess / "prompts").mkdir(parents=True)
    (sess / "responses").mkdir(parents=True)
    (sess / "prompts" / "u1.attempt0.txt").write_text("PROMPT-u1")
    (sess / "responses" / "u1.attempt1.txt").write_text(
        '{"resolved_text": "x"}')
    (sess / "prompts" / "u2.attempt0.txt").write_text("PROMPT-u2")
    (sess / "prompts" / "u3.attempt0.txt").write_text("PROMPT-u3")
    (sess / "responses" / "u3.attempt1.txt").write_text(
        '{"resolved_text": "z"}')
    store = tmp_path / "store.jsonl"
    store.write_text("".join(json.dumps(r) + "\n" for r in [
        {"outcome": "accepted", "risk_score": 0.1,
         "session_id": "s1", "unit_id": "u1", "example": {}},
        {"outcome": "accepted", "risk_score": None,
         "session_id": "s1", "unit_id": "u2", "example": {}},
        {"outcome": "accepted", "session_id": "s1", "unit_id": "u3",
         "example": {}},
    ]))
    out = tmp_path / "out.jsonl"
    r = _drive("export-lora-dataset.py", "--repo", str(repo),
               "--store", str(store), "--out", str(out))
    assert r.returncode == 0, r.stderr[-200:]
    lines = [json.loads(l) for l in
             out.read_text().splitlines() if l.strip()]
    assert len(lines) == 1, len(lines)         # only u1 exports
    assert not any('"merged"' in l["output"] for l in lines)
    assert "2 skipped" in r.stdout


# ---------------------------------------------------------------------------
# RR41-34 — caps render and set their flag; intake caps banned
# ---------------------------------------------------------------------------

def test_rr41_34_distribution_caps_state_their_flag():
    """harvest_census truncated the distribution tables at 50 (storing
    the truncated list) and the headline counted the TRUNCATED length
    as the candidate count; attribution_funnel capped at INTAKE
    ([:5]), making legacy_attr unrecoverable beyond 5. The full lists
    ride the report with totals; the render states the flag; the
    intake cap is gone."""
    H = _load("hc_rr41", "scripts/harvest_census.py")
    assert H._dist_count_line(60) == \
        "50 candidates (60 total, 50 shown)"
    assert H._dist_count_line(50) == "50 candidates"
    assert H._dist_count_line(12) == "12 candidates"
    src = (REPO / "scripts/harvest_census.py").read_text()
    assert "member_split[:50]" not in src
    assert "move_edit[:50]" not in src
    assert '"move_edit_total"' in src       # the true total rides
    fsrc = (REPO / "scripts/attribution_funnel.py").read_text()
    assert "[:5]" not in fsrc               # every intake cap is gone


def test_rr40_39_40_extension_iv_leftovers():
    """REPORT-28 Extension IV's two unfixed findings, landed with the
    round. RR40-39: the prompt profile STRICT door's bool wall stopped
    one type short of the coercion family — int() also accepts floats
    and numeric strings, and a hand-edited profile's 2.5 silently
    became 2 against the door's own law (an invalid axis RAISES naming
    the axis, never a silent fallback). RR40-40: numeric.positive_int
    truncated a fractional float to a NON-POSITIVE int (0.5 -> 0)
    crossing a wall that documents positive-integer semantics (RF-837:
    the value must be exactly representable; a JSON 2048.0 loads)."""
    from capybase.numeric import positive_int
    from capybase.prompt_profile import PromptProfile
    assert positive_int(2048.0) == 2048
    assert positive_int(0.5) is None
    assert positive_int(1.5) is None
    assert positive_int(True) is None
    assert positive_int("8") is None
    assert positive_int(4) == 4
    for bad in (2.5, "3", True):
        try:
            PromptProfile.from_dict({"example_limit": bad})
        except ValueError as e:
            assert "example_limit" in str(e), e
        else:
            raise AssertionError(f"accepted {bad!r}")
    assert PromptProfile.from_dict({"example_limit": 3}).example_limit == 3
