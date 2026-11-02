"""M13-6 (S30-57): FUTURE-CONFLICT FORECASTING — the registration's
laws pinned: LOW IS EARNED, never defaulted (dry-run cleanliness or
the structural empty-remaining series — static quietness reads
UNKNOWN because NO_KNOWN_DOWNSTREAM never claims safety); extraction
gaps and ambiguous/exhausted lookaheads read UNKNOWN with the reason
recorded; a clean lookahead does not override unknown extraction
BEHIND its horizon; sensitive regions read MEDIUM (plausible, not
proven); a conflict proven by dry run reads HIGH; and every forecast
carries kind="forecast_metadata" — never a correctness
classification."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from capybase.forecast import (
    HIGH,
    LOW,
    MEDIUM,
    UNKNOWN,
    forecast_future_conflicts,
)
from capybase.lookahead import (
    ALREADY_SATISFIED,
    AMBIGUOUS,
    BUDGET_EXHAUSTED,
    Budget,
    LookaheadEvidence,
    LookaheadProvider,
)
from capybase.series_plan import build_downstream_map, build_series_plan


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True,
                          capture_output=True, text=True)


def _ev(classification):
    return LookaheadEvidence(classification=classification)


def _repo_with(tmp_path, prefix, commits):
    """commits: list of (msg, {file: text}); returns (repo, base,
    shas)."""
    repo = Path(tempfile.mkdtemp(prefix=prefix, dir=str(tmp_path)))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
         "commit", "-qm", "seed", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD").stdout.strip()
    shas = []
    for msg, files in commits:
        for name, text in files.items():
            (repo / name).write_text(text)
        _git(repo, "add", "-A")
        _git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
             "commit", "-qm", msg)
        shas.append(_git(repo, "rev-parse", "HEAD").stdout.strip())
    return repo, base, shas


def test_the_empty_remaining_series_is_structurally_low():
    f = forecast_future_conflicts(remaining=0)
    assert (f.label, f.basis) == (LOW, "STRUCTURAL")
    assert f.kind == "forecast_metadata"


def test_lookahead_conflict_reads_high():
    f = forecast_future_conflicts(lookahead=[_ev("CONFLICT")],
                                  remaining=2)
    assert (f.label, f.basis) == (HIGH, "LOOKAHEAD")


def test_lookahead_cleanliness_earns_low():
    f = forecast_future_conflicts(
        lookahead=[_ev("CLEAN"), _ev(ALREADY_SATISFIED)], remaining=2)
    assert (f.label, f.basis) == (LOW, "LOOKAHEAD")
    assert f.horizon  # the evidence's bound is recorded
    assert f.kind == "forecast_metadata"


def test_an_ambiguous_lookahead_reads_unknown():
    for bad in (AMBIGUOUS, BUDGET_EXHAUSTED):
        f = forecast_future_conflicts(
            lookahead=[_ev("CLEAN"), _ev(bad)], remaining=2)
        assert f.label == UNKNOWN, bad
        assert f.unknown_reasons  # the reason is recorded, never silent


def test_a_clean_lookahead_does_not_override_unknowns_behind_it(
        tmp_path):
    """Dry-run cleanliness covers at most two commits; a map still
    showing extraction gaps BEHIND the horizon downgrades to UNKNOWN
    — lack of evidence is never silently LOW."""
    repo, base, shas = _repo_with(tmp_path, "m13-fc-unk-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 unrelated", {"b.txt": "hello\n"}),
    ])
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    assert dmap.unknown_later == [] and dmap.accumulation == "OK"
    # force the behind-horizon shape: an unknown later extraction
    dmap.unknown_later = [shas[1]]
    f = forecast_future_conflicts(
        dmap=dmap, lookahead=[_ev("CLEAN"), _ev("CLEAN")], remaining=5)
    assert f.label == UNKNOWN
    assert f.unknown_reasons


def test_static_sensitive_regions_read_medium(tmp_path):
    repo, base, _ = _repo_with(tmp_path, "m13-fc-med-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 edit foo", {"a.py": "def foo():\n    return 2\n"}),
    ])
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    f = forecast_future_conflicts(dmap=dmap, remaining=1)
    assert (f.label, f.basis) == (MEDIUM, "STATIC")
    assert f.sensitive_regions >= 1


def test_static_quietness_is_unknown_never_low(tmp_path):
    """THE LAW: no sensitive regions and clean extraction still
    reads UNKNOWN — the map's NO_KNOWN_DOWNSTREAM never claims
    safety, so the static layer cannot earn LOW."""
    repo, base, _ = _repo_with(tmp_path, "m13-fc-quiet-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 unrelated", {"b.txt": "hello\n"}),
    ])
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    f = forecast_future_conflicts(dmap=dmap, remaining=1)
    assert (f.label, f.basis) == (UNKNOWN, "STATIC")
    assert any("never claims safety" in r for r in f.unknown_reasons)


def test_extraction_gaps_read_unknown(tmp_path):
    repo, base, shas = _repo_with(tmp_path, "m13-fc-gap-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 unrelated", {"b.txt": "hello\n"}),
    ])
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    dmap.unknown_later = [shas[1]]
    f = forecast_future_conflicts(dmap=dmap, remaining=1)
    assert f.label == UNKNOWN
    assert any(shas[1] in r for r in f.unknown_reasons)


def test_no_evidence_at_all_reads_unknown():
    f = forecast_future_conflicts(remaining=3)
    assert (f.label, f.basis) == (UNKNOWN, "NONE")
    assert f.unknown_reasons == ["no evidence at all"]


def test_an_unrecognized_classification_never_reads_low():
    """THE CLOSED-VOCABULARY TRAP: a future M13-5 classification
    added outside the known set must read UNKNOWN loudly — never
    fall through to LOW by accident."""
    f = forecast_future_conflicts(
        lookahead=[_ev("CLEAN"), _ev("FUZZY")], remaining=2)
    assert f.label == UNKNOWN
    assert any("FUZZY" in r for r in f.unknown_reasons)


def test_beyond_horizon_sensitivity_reads_medium(tmp_path):
    """A demonstrable touch from a commit the dry run never covered
    is positive evidence of future involvement: MEDIUM, not LOW.
    Within-horizon touchers ARE covered by the dry run — LOW
    stands when every toucher was simulated clean."""
    # three commits: C3 (not simulated) touches a.py -> beyond
    repo, base, shas = _repo_with(tmp_path, "m13-fc-beyond-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 unrelated", {"b.txt": "hello\n"}),
        ("C3 edit foo", {"a.py": "def foo():\n    return 2\n"}),
    ])
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    tree_a = _git(repo, "rev-parse",
                  f"{shas[0]}^{{tree}}").stdout.strip()
    p = LookaheadProvider(repo)
    e1 = p.simulate_next(tree_a, shas[1], Budget(64))
    assert e1.classification == "CLEAN" and e1.commit == shas[1]
    f = forecast_future_conflicts(dmap=dmap, lookahead=[e1],
                                  remaining=2)
    assert f.label == MEDIUM and f.sensitive_regions >= 1
    # the counterpart: the ONLY toucher is within the horizon
    repo2, base2, shas2 = _repo_with(tmp_path, "m13-fc-within-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 edit foo", {"a.py": "def foo():\n    return 2\n"}),
    ])
    plan2 = build_series_plan(repo2, base2, "HEAD")
    dmap2 = build_downstream_map(plan2, 0)
    e2 = LookaheadProvider(repo2).simulate_next(
        _git(repo2, "rev-parse", f"{shas2[0]}^{{tree}}").stdout.strip(),
        shas2[1], Budget(64))
    assert e2.classification == "CLEAN"
    f2 = forecast_future_conflicts(dmap=dmap2, lookahead=[e2],
                                   remaining=1)
    assert f2.label == LOW


def test_contradictory_nothing_remaining_reads_unknown(tmp_path):
    """remaining=0 with a map still showing extraction gaps is
    contradictory input — LOW on contradiction would be optimistic."""
    repo, base, shas = _repo_with(tmp_path, "m13-fc-contra-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 unrelated", {"b.txt": "hello\n"}),
    ])
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    dmap.unknown_later = [shas[1]]
    f = forecast_future_conflicts(dmap=dmap, remaining=0)
    assert f.label == UNKNOWN
    assert f.unknown_reasons


def test_the_forecast_is_pure_no_budget_no_repo(tmp_path):
    """Forecasting never starves the current resolution: the call
    spends no budget and touches no repository — proven by running
    it mid-flight between two lookahead simulations of the SAME
    budget lifecycle (the spend is compared before/after, not to a
    hard-coded step count)."""
    repo, base, shas = _repo_with(tmp_path, "m13-fc-pure-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 edit foo", {"a.py": "def foo():\n    return 2\n"}),
    ])
    p = LookaheadProvider(repo)
    b = Budget(64)
    e1 = p.simulate_next(_git(repo, "rev-parse",
                              f"{shas[0]}^{{tree}}").stdout.strip(),
                         shas[1], b)
    spent_before = b.spent
    f = forecast_future_conflicts(lookahead=[e1], remaining=1)
    assert f.label == LOW
    assert b.spent == spent_before    # the forecast spent nothing


def test_rr17_33_a_region_touched_within_and_beyond_reads_at_or_beyond(tmp_path):
    """RR17-33 (fails pre-fix): the horizon test is existential — a
    region touched by BOTH a simulated (within-horizon, proven
    clean) commit AND a future (beyond-horizon) commit still reads
    MEDIUM, but the reason string said 'touched ONLY beyond',
    telling the operator the dry run never exercised the region.
    The wording now matches the quantifier: 'at or beyond'."""
    # C2 AND C3 both touch a.py; only C2 is simulated
    repo, base, shas = _repo_with(tmp_path, "m13-rr33-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 edit foo", {"a.py": "def foo():\n    return 2\n"}),
        ("C3 edit foo again", {"a.py": "def foo():\n    return 3\n"}),
    ])
    plan = build_series_plan(repo, base, "HEAD")
    dmap = build_downstream_map(plan, 0)
    tree_a = _git(repo, "rev-parse",
                  f"{shas[0]}^{{tree}}").stdout.strip()
    p = LookaheadProvider(repo)
    e1 = p.simulate_next(tree_a, shas[1], Budget(64))
    assert e1.classification == "CLEAN" and e1.commit == shas[1]
    f = forecast_future_conflicts(dmap=dmap, lookahead=[e1],
                                  remaining=2)
    assert f.label == MEDIUM
    assert any("at or beyond" in r for r in f.unknown_reasons)
    assert not any("only beyond" in r for r in f.unknown_reasons)


def test_rr24_18_every_lookahead_verdict_carries_its_horizon(tmp_path):
    """RR24-18 (fails pre-fix): the MEDIUM beyond-horizon leg (and
    its twin, the UNKNOWN extraction-gap leg the report missed)
    returned basis='LOOKAHEAD' with horizon defaulting to '' — only
    the LOW leg recorded the bound, so any non-LOW lookahead verdict
    read as uncalibrated to horizon-inspecting consumers (scheduler
    advisories, telemetry). Every LOOKAHEAD verdict now carries the
    same 'N commit(s), M13-5 bound' string."""
    repo, base, shas = _repo_with(tmp_path, "rr24-18-", [
        ("C1 add foo", {"a.py": "def foo():\n    return 1\n"}),
        ("C2 unrelated", {"b.txt": "hello\n"}),
    ])
    plan = build_series_plan(repo, base, "HEAD")
    # the UNKNOWN leg: extraction gaps behind the horizon
    dmap = build_downstream_map(plan, 0)
    dmap.unknown_later = [shas[1]]
    f = forecast_future_conflicts(
        dmap=dmap, lookahead=[_ev("CLEAN"), _ev("CLEAN")], remaining=5)
    assert f.label == UNKNOWN and f.basis == "LOOKAHEAD"
    assert f.horizon == "2 commit(s), M13-5 bound"   # pre-fix: ''

    # the MEDIUM leg: a sensitive region touched beyond the horizon
    dmap2 = build_downstream_map(plan, 0)
    dmap2.regions = ["r1"]
    dmap2.touches = {"r1": [_Touch(shas[1])]}
    dmap2.sensitivity = lambda r: "SENSITIVE"
    f2 = forecast_future_conflicts(
        dmap=dmap2, lookahead=[_ev("CLEAN")], remaining=5)
    assert f2.label == MEDIUM and f2.basis == "LOOKAHEAD"
    assert f2.horizon == "1 commit(s), M13-5 bound"  # pre-fix: ''

    # control: the LOW leg's horizon rides unchanged
    f3 = forecast_future_conflicts(
        lookahead=[_ev("CLEAN"), _ev("CLEAN")], remaining=2)
    assert f3.horizon == "2 commit(s), M13-5 bound"


class _Touch:
    def __init__(self, sha):
        self.later_sha = sha
