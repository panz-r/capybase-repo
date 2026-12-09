"""P7: the shadow statistics — real flag-on sessions folded by the
aggregator, asserting the denominators and THE HEADLINE.

The headline's both branches: the EOF-adjacent conflict (one-sided
anchors) is NOT transport-grade -> unambiguous=False; a VALUE conflict
in a stable-surroundings file (both sides rewrote the same line, the
neighbors untouched) maps TWO_SIDED -> unambiguous=True. That second
shape is the arc's motivating case: the conflict whose edit relocates
perfectly.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from capybase.adapters.llm_openai import LLMResponse
import pytest

from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.patch_map.stats import UNIQUELY_LOCATABLE, aggregate_roots
from capybase.patch_map.types import MappingKind
from capybase.resolution_engine import ResolutionEngine

@pytest.fixture(autouse=True)
def _no_patch_map(monkeypatch):
    """P21's coarse kill switch: the whole patch-map layer (shadow
    passes + the rescue) is default-ON; THIS suite tests the resolver's
    own machinery, which is the layer's designated fall-through — run
    it with the layer off (the flag-setting tests override locally)."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")


from tests.conftest import git


class CyclingClient:
    def __init__(self, responses: list[str]):
        self.responses = list(responses)

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        if len(self.responses) > 1:
            return LLMResponse(text=self.responses.pop(0))
        return LLMResponse(text=self.responses[0])


class FailingClient:
    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        return LLMResponse(text=json.dumps(
            {"resolved_text": "    x\n<<<<<<< still\n"}))


class FailingClient:
    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        return LLMResponse(text=json.dumps(
            {"resolved_text": "    x\n<<<<<<< still\n"}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    return cfg


def _payload(text: str) -> str:
    return json.dumps(
        {"resolved_text": text, "explanation": "merge",
         "self_reported_confidence": 0.8})


def _run_flagged(repo: Path, client):
    import capybase.orchestrator as om

    class _Env:
        def __enter__(self):
            self._old = om.__dict__.get("_PM", None)
            return self

        def __exit__(self, *a):
            return False

    # the orchestrator reads the env at call time — set it for the run
    import os
    old = os.environ.get("CAPYBASE_PATCH_MAP")
    os.environ["CAPYBASE_PATCH_MAP"] = "1"
    try:
        engine = ResolutionEngine(_config(repo).model, client=client)
        return run_candidate_rebase(
            _config(repo), repo, "main", resolution_engine=engine)
    finally:
        if old is None:
            os.environ.pop("CAPYBASE_PATCH_MAP", None)
        else:
            os.environ["CAPYBASE_PATCH_MAP"] = old


def _value_conflict_repo(tmp_path: Path, name: str) -> Path:
    """Both sides rewrite the SAME line differently (the classic value
    conflict); the file's other lines are untouched — the conflict's Δ
    (replace X->Y) maps TWO_SIDED against the rebased HEAD."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "cfg.py").write_text("header\nvalue = 0\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "base")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "cfg.py").write_text("header\nvalue = 111\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "feat: value 111")
    git(repo, "checkout", "-q", "main")
    (repo / "cfg.py").write_text("header\nvalue = 222\nfooter\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "main: value 222")
    git(repo, "checkout", "-q", "feat")
    return repo


def test_stats_headline_both_branches(tmp_path):
    """One clean session (denominators, no conflicts) + two conflict
    sessions: the EOF-adjacent conflict is NOT transport-grade; the
    value conflict IS — the headline is the exact fraction."""
    # session 1: the flag-on conflict — EOF-adjacent replace (one-sided)
    repo1 = tmp_path / "r1"
    repo1.mkdir()
    git(repo1, "init", "-q", "-b", "main")
    (repo1 / "app.py").write_text('def greet():\n    return "hello"\n')
    git(repo1, "add", "-A")
    git(repo1, "commit", "-qm", "base")
    git(repo1, "checkout", "-q", "-b", "feat")
    (repo1 / "app.py").write_text('def greet():\n    return "howdy"\n')
    git(repo1, "add", "-A")
    git(repo1, "commit", "-qm", "feat: howdy")
    git(repo1, "checkout", "-q", "main")
    (repo1 / "app.py").write_text('def greet():\n    return "hi"\n')
    git(repo1, "add", "-A")
    git(repo1, "commit", "-qm", "main: hi")
    git(repo1, "checkout", "-q", "feat")
    r1 = _run_flagged(repo1, FailingClient())
    assert r1.escalated

    # session 2: the VALUE conflict — two-sided anchors, transport-grade
    repo2 = _value_conflict_repo(tmp_path, "r2")
    r2 = _run_flagged(repo2, FailingClient())
    assert r2.escalated

    stats = aggregate_roots([repo1, repo2])
    assert stats.sessions_scanned >= 2
    assert stats.conflicts == 2
    # the LOCATABLE headline: the value conflict's edits were uniquely
    # locatable (stable surrounding anchors); the EOF-adjacent
    # conflict's replace is ONE_SIDED (2-line file) -> not locatable
    assert stats.conflicts_unambiguous == 1
    assert stats.locatable_pct == 50.0
    # THE ELIGIBLE headline (the Milestone-2 opportunity number): the
    # value conflict's replace is APPLY/BLOCKED-free... it maps
    # TWO_SIDED but the target line holds 222 (diverged) -> BLOCKED;
    # the EOF-adjacent conflict is one-sided -> UNSUPPORTED
    assert stats.conflicts_fully_eligible == 0
    assert stats.eligible_pct == 0.0
    assert stats.conflicts_eligibility_kinds.get("blocked", 0) == 1
    assert stats.conflicts_eligibility_kinds.get("unsupported", 0) == 1
    # the uniquely-locatable set sanity
    assert UNIQUELY_LOCATABLE == frozenset({"exact", "two_sided_anchor"})
    # the series denominators exist (every session maps its commits)
    assert stats.series_commits >= 2
    assert sum(stats.series_kinds.values()) >= stats.series_commits


def test_stats_script_human_summary(tmp_path, capsys):
    """The script's default output: the human summary renders the
    headline line for a repo with a clean-mapping conflict."""
    repo = _value_conflict_repo(tmp_path, "r4")
    _run_flagged(repo, FailingClient())
    from scripts.patch_map_stats import main
    assert main([str(repo)]) == 0
    out = capsys.readouterr().out
    assert "uniquely locatable: 1/1 conflicted commits (100.0%)" in out
    assert "transport-eligible: 0/1 conflicted commits (0.0%)" in out


def test_stats_script_json(tmp_path):
    """The script's machine-readable form over one repo root."""
    import subprocess
    repo = _value_conflict_repo(tmp_path, "r3")
    _run_flagged(repo, FailingClient())
    # RR50-09: derived paths, not machine-coupled absolutes (the old
    # /w/capybase/... literals failed loudly on any other checkout)
    _repo_root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, str(_repo_root / "scripts" / "patch_map_stats.py"),
         "--json", str(repo)],
        capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["conflicts"] >= 1
    assert data["locatable_pct"] == 100.0
    assert data["eligible_pct"] == 0.0  # the value conflict diverged
    assert data["series_commits"] >= 1


def test_double_emitted_conflict_counts_once(tmp_path, monkeypatch):
    """With BOTH flags on (the shadow series + the transport), a
    fall-through conflict emits patch_map_conflict twice (the rescue's
    attempt, then P6b's shadow pass at gather) — the funnel counts each
    CONFLICT once."""
    import os

    repo = _value_conflict_repo(tmp_path, "r-both")
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "1")
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "1")
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.escalated
    journal = (Path(report.state_path).parent / "session"
               / "journal.jsonl")
    events = [json.loads(line) for line in journal.read_text().splitlines()]
    emitted = [e for e in events
               if e.get("event_type") == "patch_map_conflict"]
    assert len(emitted) == 2, "the double-emission precondition"
    stats = aggregate_roots([repo])
    assert stats.conflicts == 1  # ONE conflict, counted once
    assert stats.conflicts_unambiguous == 1
    assert stats.conflicts_fully_eligible == 0


# ---------------------------------------------------------------------------
# P19: the partial arm's funnel — obligation provenance, residual
# reduction, compose verdicts, model burden.
# ---------------------------------------------------------------------------


def _partial_journal(tmp_path: Path) -> Path:
    """A synthetic session journal carrying the P17b/P18/P16 events."""
    d = tmp_path / "session"
    d.mkdir(parents=True)
    ev = [
        {"event_type": "patch_map_residual",
         "payload": {"commit": "c1", "path": "f.py", "change_id": "x1",
                     "reason": "target_diverged",
                     "compose_verdict": "residual",
                     "compose_reason": "overlap"}},
        {"event_type": "patch_map_partial",
         "payload": {"commit": "c1", "applies": 8, "satisfied": 4,
                     "residuals": 3, "paths": ["f.py"],
                     "obligations": [
                         {"id": "o1", "state": "transported"},
                         {"id": "o2", "state": "satisfied"},
                         {"id": "o3", "state": "resolved_residual",
                          "via": "deterministic_structural"},
                         {"id": "o4", "state": "resolved_residual",
                          "via": "combination_search"},
                         {"id": "o5", "state": "resolved_residual"},
                     ]}},
        {"event_type": "patch_map_partial_declined",
         "payload": {"commit": "c2", "reason":
                     "unit_granularity_mismatch"}},
        {"event_type": "candidate_generated",
         "payload": {"candidate_id": "k1"}},
        {"event_type": "candidate_generated",
         "payload": {"candidate_id": "k2"}},
    ]
    (d / "journal.jsonl").write_text(
        chr(10).join(json.dumps(e) for e in ev), encoding="utf-8")
    return d.parent


def test_partial_arm_funnel(tmp_path):
    stats = aggregate_roots([_partial_journal(tmp_path)])
    assert stats.partials == 1
    assert stats.partial_declines == {"unit_granularity_mismatch": 1}
    assert stats.obligation_states == {"transported": 1, "satisfied": 1,
                                       "resolved_residual": 3}
    assert stats.obligation_via == {"deterministic_structural": 1,
                                    "combination_search": 1}
    # 1 - 3/15 = 80%
    assert stats.residual_reduction_pct == pytest.approx(80.0)
    assert stats.compose_verdicts == {"residual": 1}
    assert stats.model_calls == 2
    s = stats.summary()
    assert "partial installs : 1 (declines 1)" in s
    assert "obligation resolved_residual" in s
    assert "residual reduction (mean)" in s and "80.0%" in s
    assert "model calls" in s and s.count("model calls") == 1
    assert "model calls      : 2" in s


def test_partial_events_dedup_by_commit(tmp_path):
    root = _partial_journal(tmp_path)
    # the journal's TWO-copies shape: the same partial row AGAIN in the
    # SAME session's journal (the shadow pass / the journal's copies) —
    # one commit counts once PER SESSION (RR19-25: the dedup domain is
    # the session; the code's own comment scopes it to within-journal
    # phenomena — the rescue's attempt + the shadow pass + the copies)
    jp = root / "session" / "journal.jsonl"
    jp.write_text(jp.read_text(encoding="utf-8") + json.dumps({
        "event_type": "patch_map_partial",
        "payload": {"commit": "c1", "applies": 8, "satisfied": 4,
                    "residuals": 3, "obligations": [
                        {"id": "o1", "state": "transported"}]}}) + "\n",
        encoding="utf-8")
    stats = aggregate_roots([root])
    assert stats.partials == 1
    assert stats.obligation_states["transported"] == 1


def test_rr19_25_dedup_domain_is_the_session_not_the_aggregate(tmp_path):
    """RR19-25 (fails pre-fix): the conflict/partial dedup keyed the
    SHARED accumulator's seen-sets, so session 2's observation of the
    same commit was dropped while its series_commits counted — numerator
    and denominator in different domains, the conflict rate halved
    across two strategies replaying one commit range (probe pre-fix:
    2 sessions, series 2, conflicts 1). The dedup's own comment names
    its domain ('the rescue's attempt + the shadow pass, and the
    journal's two copies') — all WITHIN one session; a second session
    observing the same commit (a competing strategy, a retained re-run)
    is a fresh observation. This pin also RECALIBRATES the sibling
    test_partial_events_dedup_by_commit above, whose session2-dir
    'copy' froze the incoherent global domain (series_commits was
    never deduped — copies in separate dirs would corrupt the ratio
    regardless)."""
    ev = [
        {"event_type": "patch_map", "payload": {"counts": {"mapped": 3}}},
        {"event_type": "patch_map_conflict",
         "payload": {"commit": "abc1234", "counts": {"insert": 1},
                     "eligibility_counts": {"supported": 1}}},
        # the within-session second copy (the shadow pass) — deduped
        {"event_type": "patch_map_conflict",
         "payload": {"commit": "abc1234", "counts": {"insert": 1},
                     "eligibility_counts": {"supported": 1}}},
        {"event_type": "patch_map_partial",
         "payload": {"commit": "abc1234", "obligations": [],
                     "applies": 0, "satisfied": 0, "residuals": 0}},
    ]
    blob = "\n".join(json.dumps(e) for e in ev) + "\n"
    for name in ("greedy", "mcts"):
        d = tmp_path / name
        d.mkdir()
        (d / "journal.jsonl").write_text(blob, encoding="utf-8")
    stats = aggregate_roots([tmp_path])
    assert stats.sessions_scanned == 2
    assert stats.series_commits == 2
    assert stats.conflicts == 2, (
        "each session's observation of the commit is a real conflict; "
        f"got {stats.conflicts}")
    assert stats.conflict_kinds.get("insert") == 2
    assert stats.partials == 2, stats.partials


def test_rr20_76_direct_session_root_scans_its_own_sessions(tmp_path):
    """RR20-76 (fails pre-fix): the direct-session branch set
    candidates = [root] (a DIRECTORY), but the loop treats candidates
    as JOURNAL FILES and steps j.parent — so a direct session root
    aggregated its own PARENT, where no journal lives, and came back
    sessions_scanned=0 (probe pre-fix: direct root 0, the same
    session via its parent 1 — the docstring's own promised shape
    'or direct session dirs' was dead)."""
    sess = tmp_path / "sess-42"
    sess.mkdir()
    (sess / "journal.jsonl").write_text(json.dumps({
        "event_type": "patch_map_partial",
        "payload": {"commit": "c1", "applies": 8, "satisfied": 4,
                    "residuals": 3, "obligations": [
                        {"id": "o1", "state": "transported"}]}}) + "\n",
        encoding="utf-8")
    # the direct-session shape: the session dir ITSELF is the root
    stats = aggregate_roots([sess])
    assert stats.sessions_scanned == 1
    assert stats.partials == 1
    # the parent-root glob shape finds the same session...
    stats2 = aggregate_roots([tmp_path])
    assert stats2.sessions_scanned == 1
    assert stats2.partials == 1
    # ...and the two shapes agree on the session's identity: passing
    # BOTH roots still counts the session ONCE (the seen-set dedup)
    stats3 = aggregate_roots([sess, tmp_path])
    assert stats3.sessions_scanned == 1
    assert stats3.partials == 1


def test_rr23_24_non_dict_lines_and_refused_reads_never_crash_the_sweep(
        tmp_path):
    """RR23-24 (fails pre-fix): aggregate_session read the journal
    bare and trusted json.loads' output shape — a line parsing to a
    NON-DICT ('[\"array\", \"value\"]') raised AttributeError at
    ev.get, a truthy non-dict payload ('payload': 'scalar') raised
    at payload.get, and a journal the OS refused between is_file()
    and the read raised OSError — any one of them killed the whole
    stats sweep for every session in the tree (probe pre-fix: all
    three legs raised). The fold is tolerant: non-dict lines count
    as errors, a torn payload REFUSES its event (never an
    empty-payload observation inflating series_commits), and a
    refused read counts one error for the session."""
    import os

    s = tmp_path / "session"
    s.mkdir()
    j = s / "journal.jsonl"
    j.write_text(
        '{"event_type": "patch_map", "payload": {"counts": '
        '{"replace": 2}}}\n'
        '["array", "value"]\n'
        '{"event_type": "patch_map", "payload": "scalar"}\n'
        '{"event_type": "patch_map_rescued"}\n'
        'not json at all\n')
    stats = aggregate_roots([tmp_path])          # pre-fix: raises
    assert stats.series_commits == 1             # the healthy event
    assert stats.rescues == 1
    assert stats.errors == 3    # non-dict + torn payload + torn line
    # the refused read: one error, the sweep survives
    os.chmod(j, 0o000)
    try:
        stats2 = aggregate_roots([tmp_path])     # pre-fix: raises
        assert stats2.errors == 1
    finally:
        os.chmod(j, 0o644)


def _journal_events(report) -> list[dict]:
    journal = Path(report.state_path).parent / "session" / "journal.jsonl"
    return [json.loads(line) for line in journal.read_text().splitlines()]


def _value_conflict_flagged(tmp_path: Path, name: str, monkeypatch):
    """The value-conflict rebase under BOTH patch-map flags: the rescue
    attempts at the conflict and the at-conflict shadow runs at gather
    — two patch_map_conflict events, two writers of report files."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "1")
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "1")
    repo = _value_conflict_repo(tmp_path, name)
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    report = run_candidate_rebase(
        _config(repo), repo, "main", resolution_engine=engine)
    assert report.escalated
    events = [e for e in _journal_events(report)
              if e.get("event_type") == "patch_map_conflict"]
    rescue = [e for e in events if "paths" in e.get("payload", {})]
    assert rescue, "the rescue's own conflict event (carries the paths)"
    return report, rescue[0]["payload"]


def test_rescue_summary_writes_its_own_filename(tmp_path, monkeypatch):
    """The at-conflict shadow (the full report) and the transport rescue
    (the flat summary) both wrote patch_map/conflict-{oid}.json — the
    last writer won and each event's report pointer could name the
    other shape. The rescue's summary carries its own filename."""
    report, payload = _value_conflict_flagged(
        tmp_path, "r-summary-file", monkeypatch)
    session = Path(report.state_path).parent / "session"
    oid12 = payload["commit"][:12]
    full = session / "patch_map" / f"conflict-{oid12}.json"
    transport = session / "patch_map" / f"conflict-{oid12}-transport.json"
    assert full.is_file(), full
    assert transport.is_file(), transport
    full_data = json.loads(full.read_text())
    t_data = json.loads(transport.read_text())
    assert "counts_by_kind" in full_data       # the shadow's full schema
    assert "files" in t_data and "counts_by_kind" not in t_data
    assert payload["report"].endswith(f"conflict-{oid12}-transport.json")


def test_rescue_summary_counts_carry_mapping_kinds(tmp_path, monkeypatch):
    """The rescue's patch_map summary promises MAPPING-kind counts under
    "counts" (its own journal event carries the bundle's kinds;
    PlannedChange carries eligibility, not MappingKind — the two
    domains stay separate). Writing the plan's eligibility counts under
    BOTH keys hands a reader eligibility values where the schema
    promises mapping kinds."""
    report, payload = _value_conflict_flagged(
        tmp_path, "r-summary-kinds", monkeypatch)
    summary = (Path(report.state_path).parent / "session" / payload["report"])
    data = json.loads(summary.read_text())
    kinds = {k.value for k in MappingKind}
    assert data["counts"], data
    assert set(data["counts"]) <= kinds, data["counts"]
