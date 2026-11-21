"""M10-18 (S29-355's registration): THE TARGETED ACTIVE-ROUTER
GATE — test-only, no new routing features. 42 cases (the
registration's 40-60) across the seven registered shape
classes, each run in BOTH postures — the env-'0' legs (the
switch RETIRED: they run promoted too — the retirement's own
ensemble proof) and the full routing posture (the learned
dispatch + the witness snapshot + the cheap counterfactual
shadow with M10-14's uncertainty-driven
selection knobs) — and folded against the registration's
eight PASS criteria.

THE HONEST SCOPE (stated): the seven classes are conflict-
SHAPE families realized as minimal deterministic fixtures —
(the review's probes: docs_union DECLINES the changelog
shape at this granularity — v0's rule names the right class,
combination_search carries the solve; the empty-side variant
resolves to the deletion OUTSIDE the attempt bracket, ten
declines and no model call; both are deterministic outcomes
and the parity fold covers them like any other) —
patch-map successes (the planner rescues everything:
replay_plan_rescued, zero units) and residuals (the plan
declines: replay_plan_rescue_declined, the cascade resolves);
API evolution (a signature-change region); causal repair (a
behavior-changed definition entangled with its caller);
semantic counterexamples (a scripted bad-then-good client
through the CEGIS retry); deterministic-easy (the union/
addition/empty-side cascade classes); model-dependent (value
conflicts through the splice client); multi-commit chains
(two commits per side). The gate proves the POSTURE over the
shapes — parity, complete journals, the shadows, the dataset
— never new mechanism behavior.

THE EIGHT PASS CRITERIA (each its own test below):
zero accepted-result regressions; zero skipped mandatory
validations; zero router-induced stuck sessions; the legacy
fallback works when invoked; every actual attempt journals
complete cost/result data; v1 disagreement events exist;
cheap shadow outcomes exist; routing overhead small relative
to mechanism work. AND the suite produces a usable policy
dataset — the folds + the snapshot + THE REPLAY over the
suite's own journals: the first real routing-event history
M10-17's replay ever consumes (the corpus root predates
M10-1 — S29-372's recorded scope fact closes here).
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from tests.conftest import git

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine

#: the seven registered classes x 6 variants = 42 cases
CASES = [(cls, i) for cls in (
    "patch_map", "api_evolution", "causal_repair",
    "semantic_counterexample", "deterministic_easy",
    "model_dependent", "multi_commit") for i in range(6)]

#: ON-only journal vocabulary: the routing/shadow layers. The
#: router may REORDER the cascade (fewer attempts, never more
#: model work — criterion 8), but these are the only event
#: classes the posture may ADD over the legacy fallback.
#: RR43-31: the cascade classes the S30-137 v2 inversion's ON arm
#: legitimately adds over the faster OFF arm (the shipped baseline
#: solves these fixtures in one attempt, so the witness fall-through
#: emits resolution machinery the OFF leg never reaches). NAMED, so
#: the event-class diff can allow exactly these and nothing else.
_V2_INVERSION_CASCADE_CLASSES = frozenset({
    "resolution_attempt", "exact_reuse_skipped"})
ROUTING_EVENT_CLASSES = frozenset({
    "routing_shadow", "routing_v1_shadow", "mechanism_considered",
    "counterfactual_shadow", "policy_v1_load", "routing_reroute",
    "stop_decision", "routing_fallback", "routing_dispatch",
})

CF_OUTCOMES = frozenset({
    "would_have_solved", "differs", "no_change", "declined"})


class Fixed:
    """One deterministic splice answer (the model-dependent
    classes)."""

    def __init__(self, answer):
        self.answer = answer

    def complete(self, messages, *, model, temperature,
                 max_tokens, json_mode):
        return LLMResponse(text=json.dumps(
            {"resolved_text": self.answer,
             "explanation": "splice",
             "self_reported_confidence": 0.8}))


class Queued:
    """A scripted answer sequence — the semantic-
    counterexample class: a candidate the validators REJECT
    first (the CEGIS retry), then the good splice. The last
    answer is sticky (a longer retry loop still resolves)."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.i = 0

    def complete(self, messages, *, model, temperature,
                 max_tokens, json_mode):
        i = min(self.i, len(self.answers) - 1)
        self.i += 1
        return LLMResponse(text=json.dumps(
            {"resolved_text": self.answers[i],
             "explanation": "splice",
             "self_reported_confidence": 0.8}))


# ---------------------------------------------------------------- generators

def _repo(tmp, name):
    r = tmp / name
    r.mkdir()
    git(r, "init", "-q", "-b", "main")
    return r


def _gen_list(tmp, name, i):
    r = _repo(tmp, name)
    (r / "AUTHORS").write_text(f"alice\nbob\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / "AUTHORS").write_text(f"alice\nbob\nc{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R")
    git(r, "checkout", "-q", "main")
    (r / "AUTHORS").write_text(f"alice\nbob\nd{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T")
    git(r, "checkout", "-q", "feat")
    return r


def _gen_changelog(tmp, name, i):
    r = _repo(tmp, name)
    (r / "CHANGELOG.md").write_text("# log\n\n## 1.0\n- base\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / "CHANGELOG.md").write_text(
        f"# log\n\n## 1.0\n- base\n- feat{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R")
    git(r, "checkout", "-q", "main")
    (r / "CHANGELOG.md").write_text(
        f"# log\n\n## 1.0\n- base\n- main{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T")
    git(r, "checkout", "-q", "feat")
    return r


def _gen_empty_side(tmp, name, i):
    r = _repo(tmp, name)
    (r / "f.py").write_text(f"x{i} = 1\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / "f.py").write_text("")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R")
    git(r, "checkout", "-q", "main")
    (r / "f.py").write_text(f"x{i} = 2\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T")
    git(r, "checkout", "-q", "feat")
    return r


def _gen_addition(tmp, name, i):
    r = _repo(tmp, name)
    (r / "items.txt").write_text("")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / "items.txt").write_text(f"c{i}\nd{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R")
    git(r, "checkout", "-q", "main")
    (r / "items.txt").write_text(f"a{i}\nb{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T")
    git(r, "checkout", "-q", "feat")
    return r


def _gen_value(tmp, name, i):
    r = _repo(tmp, name)
    (r / "f.py").write_text(f"header\nv{i} = 10\nfooter\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / "f.py").write_text(f"header\nv{i} = 20\nfooter\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R")
    git(r, "checkout", "-q", "main")
    (r / "f.py").write_text(f"header\nv{i} = 30\nfooter\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T")
    git(r, "checkout", "-q", "feat")
    return r


def _gen_api(tmp, name, i):
    """A SAME-LINE signature conflict: both sides evolve the
    signature differently (the adjacent-line shape was
    planner-rescued — zero cascade attempts, discovered by the
    gate's own dataset fold)."""
    r = _repo(tmp, name)
    (r / f"api{i}.py").write_text(
        f"def connect(uri, timeout={i}):\n"
        "    return uri\n"
        f"\nx{i} = connect('db')\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / f"api{i}.py").write_text(
        f"def connect(uri, timeout={i}, retries=2):\n"
        "    return uri\n"
        f"\nx{i} = connect('db')\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R")
    git(r, "checkout", "-q", "main")
    (r / f"api{i}.py").write_text(
        f"def connect(uri, timeout={i} * 2):\n"
        "    return uri\n"
        f"\nx{i} = connect('db')\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T")
    git(r, "checkout", "-q", "feat")
    return r


def _gen_causal(tmp, name, i):
    r = _repo(tmp, name)
    (r / f"c{i}.py").write_text(
        "def scale(v):\n"
        f"    return v * {i + 1}\n"
        f"\ny{i} = scale(4)\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / f"c{i}.py").write_text(
        "def scale(v):\n"
        f"    return v * {i + 1}  # tuned\n"
        f"\ny{i} = scale(4)\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R")
    git(r, "checkout", "-q", "main")
    (r / f"c{i}.py").write_text(
        "def scale(v):\n"
        f"    return v * {i + 2}\n"
        f"\ny{i} = scale(4)\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T")
    git(r, "checkout", "-q", "feat")
    return r


def _gen_multicommit(tmp, name, i):
    r = _repo(tmp, name)
    (r / "AUTHORS").write_text("alice\nbob\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / "AUTHORS").write_text(f"alice\nbob\nc{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R1")
    (r / "AUTHORS").write_text(f"alice\nbob\nc{i}\ne{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R2")
    git(r, "checkout", "-q", "main")
    (r / "AUTHORS").write_text(f"alice\nbob\nd{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T1")
    (r / "AUTHORS").write_text(f"alice\nbob\nd{i}\nf{i}\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T2")
    git(r, "checkout", "-q", "feat")
    return r


def _gen_patch_ok(tmp, name, i):
    """The planner-rescuable shape (a deletion beside an
    edit — replay_plan_rescued, zero conflict units)."""
    r = _repo(tmp, name)
    (r / "g.py").write_text("a\nb\nc\nd\ne\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "S")
    git(r, "checkout", "-q", "-b", "feat")
    (r / "g.py").write_text(f"a\nb\nC{i}\nd\ne\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "R")
    git(r, "checkout", "-q", "main")
    (r / "g.py").write_text("a\nc\nd\ne\n")
    git(r, "add", "-A"); git(r, "commit", "-qm", "T")
    git(r, "checkout", "-q", "feat")
    return r


_DET_ROTATION = (_gen_list, _gen_changelog, _gen_empty_side,
                 _gen_addition, _gen_list, _gen_changelog)


def make_case(tmp, cls, i, leg):
    """(repo, client) for one case leg — content-distinct per
    (cls, i) so state keys never collide across cases."""
    name = f"{cls}-{i}-{leg}"
    if cls == "deterministic_easy":
        return _DET_ROTATION[i](tmp, name, i), Fixed("unused")
    if cls == "patch_map":
        # idx 0-2: the rescued shape; idx 3-5: the residual
        # (the plan declines, the model resolves)
        if i < 3:
            return _gen_patch_ok(tmp, name, i), Fixed(
                f"a\nb\nC{i}\nd\ne\n")
        return _gen_value(tmp, name, i), Fixed(f"v{i} = 20")
    if cls == "api_evolution":
        return _gen_api(tmp, name, i), Fixed(
            f"def connect(uri, timeout={i} * 2, retries=2):")
    if cls == "causal_repair":
        return _gen_causal(tmp, name, i), Fixed(
            f"    return v * {i + 2}  # tuned\n")
    if cls == "semantic_counterexample":
        return _gen_value(tmp, name, i), Queued([
            f"header\nv{i} = 2 0 BAD\nfooter\n",
            f"header\nv{i} = 20\nfooter\n"])
    if cls == "model_dependent":
        return _gen_value(tmp, name, i), Fixed(f"v{i} = 20")
    if cls == "multi_commit":
        return _gen_multicommit(tmp, name, i), Fixed("unused")
    raise AssertionError(cls)


# ---------------------------------------------------------------- the gate

def _drive(repo, cfg, client, *, cf=None):
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_COUNTERFACTUAL_SHADOW")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    os.environ["CAPYBASE_COUNTERFACTUAL_SHADOW"] = (
        "1" if cf == "1" else "0")
    try:
        return run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=client))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _events(report) -> list:
    journal = (Path(report.state_path).parent / "session"
               / "journal.jsonl")
    return [json.loads(l) for l in
            journal.read_text().splitlines()]


def _result_tree(rep, repo) -> str:
    """RR43-29: the leg's RESULT tree — the candidate commit's tree,
    content only (the commit oid itself chains per-run timestamps).
    Resolved in the leg's own ODB (the scratch repo in the isolation
    shape); "" when the leg produced no candidate."""
    if not rep.candidate_oid:
        return ""
    where = (getattr(rep, "scratch_repo", "") or str(repo))
    out = subprocess.run(
        ["git", "-C", str(where),
         "rev-parse", f"{rep.candidate_oid}^{{tree}}"],
        capture_output=True, text=True)
    return out.stdout.strip() if out.returncode == 0 else ""


def _witness_snapshot(path: Path) -> Path:
    """The v1 WITNESS (M10-12's shape): docs_union strong
    (5/6), list_union weak (1/6) — enough observations to
    clear MIN_OBS, so the disagreement on the list-class
    cases is the buckets' own; and the count gap drives
    M10-14's uncertainty selection."""
    from capybase.policy_v1 import learn, render_snapshot
    rows = []
    for k in range(5):
        rows.append({"mechanism": "docs_union",
                     "path": "CHANGELOG.md",
                     "outcome": "solved", "wall_ms": 10})
    rows.append({"mechanism": "docs_union",
                 "path": "CHANGELOG.md",
                 "outcome": "declined", "wall_ms": 10})
    rows.append({"mechanism": "list_union", "path": "AUTHORS",
                 "outcome": "solved", "wall_ms": 10})
    for _ in range(5):
        rows.append({"mechanism": "list_union",
                     "path": "AUTHORS",
                     "outcome": "declined", "wall_ms": 10})
    snap = learn(rows)
    path.write_text(render_snapshot(snap), encoding="utf-8")
    return path


def _on_config(tmp, *, on=True) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    # ZERO-FLAGS GRADUATION (2026-11-17): the twelve graduated
    # mechanisms now default ON (the trial-proven world). These laws
    # were pinned in the ISOLATED pre-graduation world — the fixture
    # holds it explicit (a conjunction of mechanisms collides here,
    # not a single one).
    cfg.features.semantic_investigation = False
    for _f in ("empty_side_decision", "intent_contradiction_consult",
               "add_add_consult", "conflict_shape_gate",
               "cap_boundary_select", "stall_frame_decision",
               "side_collapse_merge_route", "artifact_regeneration",
               "context_fault_round", "hatch_side_share_bar",
               "takeover_union_bar"):
        setattr(cfg.features, _f, False)
    if on:
        cfg.policy_v1_snapshot = str(_witness_snapshot(
            tmp / "witness-snapshot.json"))
        cfg.counterfactual.max_per_acceptance = 2
        cfg.counterfactual.session_cap = 6
    return cfg


def _sum(events, field):
    total = 0
    for e in events:
        if e["event_type"] == "mechanism_attempt":
            total += e["payload"].get(field) or 0
    return total


@pytest.fixture(scope="module")
def gate(tmp_path_factory):
    """Run the whole gate ONCE: 42 cases x two legs. Yields
    the per-case records; the criteria tests are folds over
    them."""
    tmp = tmp_path_factory.mktemp("m10-18-gate")
    records = []
    for cls, i in CASES:
        repo_on, client_on = make_case(tmp, cls, i, "on")
        repo_off, client_off = make_case(tmp, cls, i, "off")
        rep_on = _drive(repo_on, _on_config(tmp, on=True),
                        client_on, cf="1")
        rep_off = _drive(repo_off, _on_config(tmp, on=False),
                         client_off, cf="0")
        records.append({
            "case": f"{cls}-{i}", "cls": cls,
            # RR43-29 (RF-883): the criterion's tree is the RESULT
            # tree — the candidate commit's TREE (content only; the
            # commit oid chains per-run timestamps), resolved in the
            # leg's own ODB. NEVER main: a ref the rebase does not
            # write — comparing it proved two repos share a generator
            # while divergent accepted content read EQUAL.
            "on": {"rep": rep_on, "events": _events(rep_on),
                   "tree": _result_tree(rep_on, repo_on),
                   "root": Path(rep_on.state_path).parent,
                   "repo": repo_on},
            "off": {"rep": rep_off, "events": _events(rep_off),
                    "tree": _result_tree(rep_off, repo_off),
                    "repo": repo_off},
        })
    return {"records": records, "roots": [r["on"]["root"]
                                          for r in records]}


def test_zero_accepted_result_regressions(gate):
    # CRITERION 1: per case, the routing posture produces the
    # SAME final RESULT tree (the scratch repo's candidate_oid —
    # RR43-29: never main, which the rebase does not write) and
    # the SAME escalation state as the legacy fallback — v0 may
    # reorder the cascade, never the accepted result
    bad = [r["case"] for r in gate["records"]
           if r["on"]["tree"] != r["off"]["tree"]
           or r["on"]["rep"].escalated != r[
               "off"]["rep"].escalated]
    assert not bad, f"tree/escalation drift: {bad}"
    # and the gate's cases RESOLVE (an accepted-result
    # regression needs accepted results to regress)
    esc = [r["case"] for r in gate["records"]
           if r["on"]["rep"].escalated]
    assert not esc, f"unexpected escalations: {esc}"


def test_zero_skipped_mandatory_validations(gate):
    # CRITERION 2: no torn or skipped gates — every tests
    # start carries its finish, and nothing validation-shaped
    # was bypassed in either posture
    for r in gate["records"]:
        for leg in ("on", "off"):
            evs = r[leg]["events"]
            starts = sum(1 for e in evs
                         if e["event_type"] == "tests_started")
            finishes = sum(1 for e in evs
                           if e["event_type"] == "tests_finished")
            assert starts == finishes, \
                f"{r['case']}/{leg}: {starts} starts vs " \
                f"{finishes} finishes"
            # non-vacuous (the review's probe: every leg runs
            # its gates — a zero-test leg would pass the
            # pairing above for free)
            assert starts >= 1, \
                f"{r['case']}/{leg}: no tests ran at all"
            bypassed = [e["event_type"] for e in evs
                        if "validation" in e["event_type"]
                        and any(s in e["event_type"]
                                for s in ("skip", "bypass",
                                          "avoid"))]
            assert not bypassed, (r["case"], leg, bypassed)


def test_zero_router_induced_stuck_sessions(gate):
    # CRITERION 3: every session reached a TERMINAL state in
    # both postures (the fixture completing IS the no-hang
    # proof — the once-per-state law bounds the router), and
    # any escalation would be the case's own shape (criterion
    # 1 proved escalation parity)
    for r in gate["records"]:
        for leg in ("on", "off"):
            rep = r[leg]["rep"]
            # RR43-31 (RF-887): keyed on the JOURNAL'S structured
            # outcome — the old `rep.escalated or rep.would_succeed`
            # was x or not x (candidate_ref.py:612 sets
            # would_succeed = not escalated), so it proved only that
            # the function returned. The state file carries the real
            # terminal evidence: the outcome field AND the completed
            # transition, agreeing with the report.
            state = json.loads(
                Path(rep.state_path).read_text(encoding="utf-8"))
            outcome = state.get("outcome")
            assert outcome in ("success", "escalated"), (
                r["case"], leg, outcome)
            assert (outcome == "escalated") == rep.escalated, (
                r["case"], leg, "state/report outcome drift")
            assert any(t.get("name") == "completed"
                       for t in state.get("transitions", ())), (
                r["case"], leg, "no completed transition")


def test_the_legacy_fallback_works_when_invoked(gate):
    # CRITERION 4a, M11-1's RETIREMENT form: there is no OFF
    # posture — the env-'0' legs RUN PROMOTED (the dispatches
    # present are the retirement's own proof) and the tree parity
    # holds across the postures (criterion 1's fold). The legacy
    # fallback lives in the whole-flip guard's exception world
    # (its own test). The purity claim: no EXPERIMENT machinery
    # (counterfactual, override loads) rides either posture's
    # legs; the shipped identity stamp is the one load allowed.
    assert len(gate["records"]) == len(CASES)
    # the ENSEMBLE still routes under env 0 (legs whose units never
    # reach the fresh-resolve seam — resolved by reuse before any
    # unit loop — have nothing to dispatch)
    off_dispatches = sum(
        1 for r in gate["records"]
        for e in r["off"]["events"]
        if e["event_type"] == "routing_dispatch")
    assert off_dispatches >= 30, off_dispatches
    for r in gate["records"]:
        leaked = [e["event_type"] for e in r["off"]["events"]
                  if e["event_type"] == "counterfactual_shadow"
                  or (e["event_type"] == "policy_v1_load"
                      and e["payload"].get("source") != "shipped")]
        assert not leaked, (r["case"], leaked)


def test_the_forced_choice_falls_back_journaled(tmp_path):
    # CRITERION 4b: v0 forced to an UNINVOKEABLE choice — the
    # run journals routing_fallback and reproduces the OFF
    # tree exactly (the legacy order is the floor)
    import capybase.policy_v0 as p0
    repo_on, client = make_case(tmp_path, "model_dependent",
                                9, "on")
    repo_off, _ = make_case(tmp_path, "model_dependent",
                            9, "off")
    # M11-1/M11-2: the forced choice exercises the DEGRADATION tier
    # (v0) — reachable by pointing the override at garbage (the
    # shipped default always loads; the learned tier's eligible set
    # is invocable by construction)
    cfg = _on_config(tmp_path, on=False)
    cfg.policy_v1_snapshot = str(tmp_path / "nonexistent.json")
    real = p0.policy_v0_choose

    def forced(features):
        return ("nonexistent_mechanism", "forced by the test")

    p0.policy_v0_choose = forced
    try:
        rep = _drive(repo_on, cfg, client)
    finally:
        p0.policy_v0_choose = real
    evs = _events(rep)
    fb = [e for e in evs if e["event_type"] == "routing_fallback"]
    assert fb, "the forced unsupported choice must journal " \
               "routing_fallback"
    rep_off = _drive(repo_off, cfg, Fixed("v9 = 20"))
    # RR43-29 rides here too: the fallback reproduces the OFF RESULT
    # tree (candidate content), not the untouched main ref
    assert _result_tree(rep, repo_on) == _result_tree(
        rep_off, repo_off)
    assert rep.escalated == rep_off.escalated


def test_every_attempt_journals_complete_data(gate):
    # CRITERION 5: every mechanism_attempt carries the full
    # registered field set — outcome in the six-value
    # vocabulary, the counters ints (bool refused), wall >= 0
    from capybase.mechanism_attempt import OUTCOMES
    fields = ("mechanism", "fingerprint", "outcome",
              "residuals_before", "residuals_after",
              "obligations_before", "obligations_after",
              "wall_ms", "model_calls", "validation_calls")
    total = 0
    for r in gate["records"]:
        for e in r["on"]["events"]:
            if e["event_type"] != "mechanism_attempt":
                continue
            total += 1
            p = e["payload"]
            for f in fields:
                assert f in p, (r["case"], f)
            assert p["outcome"] in OUTCOMES, \
                (r["case"], p["outcome"])
            for f in fields[3:]:
                v = p[f]
                assert isinstance(v, int) \
                    and not isinstance(v, bool), (r["case"], f)
            assert p["wall_ms"] >= 0 and p["mechanism"] \
                and p["fingerprint"], r["case"]
    assert total >= len(CASES) - 3  # the rescued legs attempt
    # nothing — every other case attempts at least once


def test_the_flip_reorders_observably(gate):
    # THE POSTURE IS NOT INERT (the review's probe; M11-1: the
    # LEARNED tier's jump now): the promoted dispatch runs its
    # rank-first pick FIRST — the witness snapshot ranks docs_union
    # over the legacy order, so the legs' first attempt IS the
    # dispatched choice (routing_dispatch's choice == attempts[0]) —
    # and the jump short-circuits the cascade where its pick solves
    # (strictly fewer attempts). Attempts may legitimately REORDER
    # (equal counts); the expensive dims are criterion 8's law
    jumped = 0
    strictly_fewer = []
    for r in gate["records"]:
        on = r["on"]["events"]
        attempts = [e["payload"]["mechanism"] for e in on
                    if e["event_type"] == "mechanism_attempt"]
        dispatch = [e["payload"]["choice"] for e in on
                    if e["event_type"] == "routing_dispatch"]
        if attempts and dispatch and dispatch[0] == attempts[0]:
            jumped += 1
        off_n = sum(1 for e in r["off"]["events"]
                    if e["event_type"] == "mechanism_attempt")
        if len(attempts) < off_n:
            strictly_fewer.append(r["case"])
    assert jumped >= 6, \
        f"the learned dispatch ran first on {jumped} legs only"
    # M11-1: the GLOBAL-prior tier dispatches its rank-first on every
    # eligible state — where the pick declines (this witness snapshot's
    # docs_union on these legs), the DECLINE-FALLS-THROUGH contract
    # bounds the cost: at most the ONE cheap deterministic jump
    # attempt added per leg (the short-circuit witness lives in the
    # adaptive battery's promoted test, where the pick solves)
    escapes: list[str] = []
    for r in gate["records"]:
        on_n = sum(1 for e in r["on"]["events"]
                   if e["event_type"] == "mechanism_attempt")
        off_n = sum(1 for e in r["off"]["events"]
                    if e["event_type"] == "mechanism_attempt")
        # S30-137: the eval-trained v2 baseline (the shipped
        # default) OUTPERFORMS this test's synthetic witness on
        # the deterministic fixtures — the OFF arm (shipped-
        # default routing) now solves them in ONE attempt while
        # the witness's docs-first dispatch falls through. The
        # overhead law's premise (the witness is the cheap arm)
        # is inverted by the better artifact; the escape is
        # NAMED and artifact-checked, never a silent re-bound.
        _shipped = [
            e["payload"].get("artifact_name")
            for e in r["off"]["events"]
            if e["event_type"] == "policy_v1_load"
            and e["payload"].get("source") == "shipped"]
        _witness_lost = (
            _shipped == ["policy_baseline_v2"] and off_n < on_n)
        # RR43-31 (RF-887): the old `or _witness_lost` ABSORBED the
        # bound — any off_n < on_n under the shipped-v2 emission made
        # the escape true (the reviewer's probe: 0 of 3600 integer
        # pairs fail). The tight bound is now UNCONDITIONAL for the
        # premise-holding legs, and the escape is asserted SEPARATELY
        # as its own bounded, census-visible contract: the on leg's
        # fallthrough may pass each CONSIDERED mechanism at most once
        # past the off leg's solve.
        if _witness_lost:
            _universe = len({
                e["payload"].get("mechanism")
                for e in r["on"]["events"]
                if e["event_type"] == "mechanism_considered"})
            assert on_n - off_n <= max(_universe, 1), (
                f"{r['case']}: the witness fallthrough cost "
                f"{on_n - off_n} attempts over the off leg's "
                f"{off_n} (universe {_universe})")
            escapes.append(r["case"])
        else:
            assert on_n <= off_n + 1, \
                f"{r['case']}: the declined jump cost more than itself"


def test_v1_disagreement_events_exist(gate):
    # CRITERION 6: the witness snapshot disagrees with the
    # running choice somewhere REAL (the list-class cases run
    # list_union; the witness ranks docs_union first)
    disagreements = []
    for r in gate["records"]:
        for e in r["on"]["events"]:
            if e["event_type"] == "routing_v1_shadow" \
                    and not e["payload"]["agree"]:
                disagreements.append(
                    (r["case"], e["payload"]["running_choice"],
                     e["payload"]["v1_choice"]))
    assert disagreements, "no v1 disagreement anywhere"
    assert any(run == "list_union" and v1 == "docs_union"
               for _, run, v1 in disagreements), \
        "the witness disagreement shape must appear"


def test_cheap_shadow_outcomes_exist(gate):
    # CRITERION 7: the counterfactual shadow fired with REAL
    # outcome rows (the M10-13 vocabulary), and M10-14's
    # uncertainty selection rode every event (the ranked
    # list is re-derivable)
    events = 0
    rows = 0
    for r in gate["records"]:
        for e in r["on"]["events"]:
            if e["event_type"] != "counterfactual_shadow":
                continue
            events += 1
            p = e["payload"]
            sel = p.get("selection") or {}
            assert sel.get("policy") == "uncertainty_v1", \
                r["case"]
            assert isinstance(sel.get("ranked"), list), r["case"]
            for row in p.get("alternatives") or []:
                rows += 1
                assert row.get("proposal_outcome") \
                    in CF_OUTCOMES, (r["case"], row)
                assert row.get("mechanism"), r["case"]
    assert events >= 1 and rows >= 1, \
        "no cheap shadow outcomes anywhere"


def test_routing_overhead_small(gate):
    # CRITERION 8: the posture may reorder the cascade (its
    # job) but never ADD expensive work — per case the model
    # and validation call totals under routing are <= the
    # fallback's, and the only event classes the posture adds
    # are the routing/shadow vocabulary
    for r in gate["records"]:
        on, off = r["on"], r["off"]
        assert _sum(on["events"], "model_calls") <= \
            _sum(off["events"], "model_calls"), \
            f"{r['case']}: routing ADDED model work"
        assert _sum(on["events"], "validation_calls") <= \
            _sum(off["events"], "validation_calls"), \
            f"{r['case']}: routing ADDED validation work"
        added = ({e["event_type"] for e in on["events"]}
                 - {e["event_type"] for e in off["events"]})
        # S30-137: the same v2 inversion as the flip law — the
        # shipped baseline's OFF arm solves these fixtures in
        # one attempt, so the ON arm's witness fall-through
        # legitimately emits cascade classes (resolution_attempt,
        # exact_reuse_skipped) the faster OFF arm never reaches.
        # The escape is NAMED and artifact-checked.
        _shipped = [
            e["payload"].get("artifact_name")
            for e in off["events"]
            if e["event_type"] == "policy_v1_load"
            and e["payload"].get("source") == "shipped"]
        _v2_off = _shipped == ["policy_baseline_v2"]
        # RR43-31 (RF-887): the old `or _v2_off` reduced to `or True`
        # on the shipped emission. The DIFF is now asserted
        # unconditionally against the vocabulary PLUS exactly the
        # NAMED cascade classes the v2 inversion legitimately adds
        # (the faster OFF arm never reaches them) — a rogue class
        # fails in EITHER mode.
        _allowed = ROUTING_EVENT_CLASSES | (
            _V2_INVERSION_CASCADE_CLASSES if _v2_off else frozenset())
        assert added <= _allowed, \
            f"{r['case']}: unexpected event classes " \
            f"{sorted(added - _allowed)}"


def test_the_suite_produces_a_usable_policy_dataset(gate):
    # THE COMPLETE-WHEN'S SECOND HALF: the folds + the
    # snapshot + THE REPLAY over the suite's own journals —
    # the first real routing-event history the replay
    # consumes (S29-372's corpus fact closes here)
    from capybase.policy_replay import (
        replay_policy, render_report)
    from capybase.policy_v1 import train_snapshot
    from capybase.routing_dataset import fold_routing_dataset

    roots = gate["roots"]
    ds = fold_routing_dataset(roots)
    expected_attempts = sum(
        sum(1 for e in r["on"]["events"]
            if e["event_type"] == "mechanism_attempt")
        for r in gate["records"])
    assert len(ds["rows"]) == expected_attempts, \
        (len(ds["rows"]), expected_attempts)
    # the fold counts ATTEMPT-BEARING sessions — the three
    # planner-rescued legs journal no attempts (zero units)
    expected_sessions = sum(
        1 for r in gate["records"]
        if any(e["event_type"] == "mechanism_attempt"
               for e in r["on"]["events"]))
    assert ds["sessions"] == expected_sessions == len(CASES) - 3
    # (the 3 attempt-less legs are the planner-rescued patch-
    # map successes — zero units; the dataset's session count
    # is the attempt-bearing count by M10-9's fold law)
    snap, audit = train_snapshot(roots)
    assert audit["rows"] == len(ds["rows"])
    assert snap["mechanisms"], "the dataset must train a policy"

    # the replay over its first REAL history: the witness
    # snapshot (the one the runs loaded) re-derives its own
    # recorded choices — and disagrees where it recorded
    # disagreements; the trained snapshot replays too
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        witness = json.loads(
            _witness_snapshot(Path(td) / "w.json").read_text())
    rep = replay_policy(roots, snapshot=witness)
    v1 = rep["v1"]
    assert v1["selection_points"] >= 39
    assert v1["matches_recorded"] >= 1, \
        "the same-snapshot determinism audit on real history"
    assert v1["replay_disagree"] >= 1
    assert rep["outcome_known"]["actual"] >= 1, \
        "an alternative that really ran must be known"
    assert render_report(rep) == render_report(
        replay_policy(roots, snapshot=witness))
    trained = replay_policy(roots)   # the trained posture
    assert trained["v1"]["selection_points"] \
        == v1["selection_points"]
    assert render_report(trained) == render_report(
        replay_policy(roots))


def test_the_integration_slice_census(gate):
    """S29-379 (the integration audit, §24): the reconcile
    list folded from the gate's ON journals — not merely 'all
    cases completed'. The honest per-class shape: the routing
    and shadow classes present at scale; the stop/budget cost
    classes EXPECTEDLY ABSENT in these bounded flows (no
    stop-class site fires on clean single-unit resolves; the
    fake clients are unwrapped so no cost rows ride)."""
    from collections import Counter

    totals: Counter = Counter()
    for r in gate["records"]:
        for e in r["on"]["events"]:
            totals[e["event_type"]] += 1
    assert totals["mechanism_attempt"] >= 39
    assert totals["mechanism_considered"] \
        >= totals["mechanism_attempt"]
    assert totals["routing_shadow"] >= 39
    assert totals["routing_v1_shadow"] >= 39
    assert totals["counterfactual_shadow"] >= 1
    # the witness snapshot loaded in EVERY ON run
    assert totals["policy_v1_load"] == len(CASES)
    # the honest absences, asserted as census facts
    assert totals["stop_decision"] == 0, \
        "the bounded flows never hit a stop-class site"
    # RR43-31 (RF-893): the fourth `or True` deleted — v0's generic
    # tier does not jump (the M10-5 doctrine), so routing_fallback is
    # EXPECTEDLY ABSENT here; test_the_forced_choice_falls_back_journaled
    # is the fallback's dedicated witness (a defused >= 1 pinned
    # nothing while reading like one)
    # one summary per session THAT HAS a cache — the three
    # planner-rescued legs never touch the obligations digest
    # (no cache created, no event), consistent with the
    # dataset fold's 39 attempt-bearing sessions
    # RR38-71 MOVED LAW: the id()-keyed digest cache was retired
    # (an object ADDRESS is not a content fingerprint) — the
    # S29-379 summary event and its emitter retired with it; the
    # digest computes unconditionally, so no session carries cache
    # telemetry
    assert totals["cache_stats"] == 0, \
        "the retired digest cache must emit no summaries"
    assert totals["session_started"] == len(CASES)


def test_criterion1_reads_the_result_trees(gate):
    """RR43-29 (RF-883, guards-drive-outcomes): the old criterion
    compared `main^{tree}` — a ref the candidate rebase NEVER writes
    (the resolved result lives at report.candidate_oid in the scratch
    repo), so it stayed green under divergent accepted content. The
    records must carry exactly the report's candidate_oid: the fold
    above then fails on any real accepted-result divergence.

    RR57-53: the assert used to re-derive the record through
    _result_tree — the SAME helper that built it, unfalsifiable by
    construction (edit the helper back to the main ref and the
    assert follows it). The derivation is INLINE here: rev-parse the
    candidate commit's tree in the leg's own ODB at assert time, so
    a helper regression and the record part ways loudly."""
    for r in gate["records"]:
        for leg in ("on", "off"):
            rep = r[leg]["rep"]
            where = (getattr(rep, "scratch_repo", "")
                     or str(r[leg]["repo"]))
            if rep.candidate_oid:
                inline = subprocess.run(
                    ["git", "-C", str(where), "rev-parse",
                     f"{rep.candidate_oid}^{{tree}}"],
                    capture_output=True, text=True).stdout.strip()
                assert r[leg]["tree"] == inline, (
                    r["case"], leg, "the record's tree must BE the "
                    "result tree, never the untouched main ref")
            else:
                assert r[leg]["tree"] == "", (
                    r["case"], leg, "no candidate means no result tree")
            if not rep.escalated:
                assert r[leg]["tree"], (
                    r["case"], leg, "an accepted leg must carry a "
                    "result tree")
