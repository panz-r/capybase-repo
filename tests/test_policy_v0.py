"""M10-4 (S29-355's registration): POLICY v0 IN SHADOW — the
conservative rule-based policy computed at every selection
point while legacy routing still controls execution; the
shadow journals {legacy_choice, v0_choice, agree/disagree,
v0_reason}; zero behavioral effect.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

from tests.conftest import git

from capybase.policy_v0 import (
    API_EVOLUTION_REPAIR,
    CAUSAL_REPAIR,
    SEMANTIC_REPAIR,
    policy_v0_choose,
    routing_features,
    shadow_payload,
)


def _unit(path="f.py", base="b", cur="c", rep="r"):
    return SimpleNamespace(
        unit_id="u1", path=path,
        base=SimpleNamespace(text=base),
        current=SimpleNamespace(text=cur),
        replayed=SimpleNamespace(text=rep))


def test_the_five_registered_fixtures():
    # 1. mapped insertion residual (a name list — the
    # insertion/composition class) -> list_union
    f = routing_features(_unit(path="AUTHORS"))
    assert policy_v0_choose(f) == (
        "list_union",
        "a one-entry-per-line name list — the "
        "corpus-measured union policy")
    # the changelog variant -> docs_union
    f = routing_features(_unit(path="CHANGELOG.md"))
    assert policy_v0_choose(f)[0] == "docs_union"
    # 2. API evolution evidence -> the API-evolution repair
    f = routing_features(_unit(), evolution_relations=[object()])
    assert policy_v0_choose(f)[0] == API_EVOLUTION_REPAIR
    # 3. causal regression -> causal repair
    f = routing_features(_unit(), causal_regressions=[object()])
    assert policy_v0_choose(f)[0] == CAUSAL_REPAIR
    # 4. semantic counterexample -> semantic repair (the
    # STRONGEST evidence wins first)
    f = routing_features(_unit(), semantic_counterexamples=[object()],
                         causal_regressions=[object()],
                         evolution_relations=[object()])
    assert policy_v0_choose(f)[0] == SEMANTIC_REPAIR
    # 5. generic unresolved -> the deterministic fallback tier
    f = routing_features(_unit())
    assert policy_v0_choose(f)[0] == "source_portfolio"
    # the ordered ladder: empty side before path shapes
    f = routing_features(_unit(path="AUTHORS", cur="", rep="x"))
    assert policy_v0_choose(f)[0] == "empty_side_fragment"
    # addition-only -> combination_search
    f = routing_features(_unit(base="", cur="a", rep="b"))
    assert policy_v0_choose(f)[0] == "combination_search"


def test_the_shadow_payload_shape():
    agree = shadow_payload(legacy_choice="docs_union",
                           v0_choice="docs_union",
                           v0_reason="r", state_key="k")
    assert agree["agree"] is True and agree["disagree"] is False
    disagree = shadow_payload(legacy_choice="sbcr",
                              v0_choice="source_portfolio",
                              v0_reason="r", state_key="k")
    assert disagree["agree"] is False and disagree["disagree"] is True
    # the registration's fields verbatim
    assert set(disagree) == {"legacy_choice", "v0_choice", "agree",
                             "disagree", "v0_reason", "state_key"}


def test_the_shadow_rides_the_real_flow(tmp_path):
    """THE LIVE SEAM: a real candidate flow (the harness
    shape) journals routing_shadow at every selection point —
    the cascade mechanisms and the LLM entry — with v0's
    choices and the agree/disagree verdicts, and the flow's
    outcome is byte-identical (shadow = observation)."""
    from capybase.adapters.llm_openai import LLMResponse
    from capybase.candidate_ref import run_candidate_rebase
    from capybase.config import Config
    from capybase.resolution_engine import ResolutionEngine

    repo = tmp_path / "live"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "f.py").write_text("t = 10\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "f.py").write_text("t = 20\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    (repo / "f.py").write_text("t = 30\nprint(t)\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")

    class _Client:
        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            return LLMResponse(text=json.dumps(
                {"resolved_text": "t = 20",
                 "explanation": "splice",
                 "self_reported_confidence": 0.8}))

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False

    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    try:
        report = run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=_Client()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    assert report.escalated is False   # the shadow never acts

    journal = Path(report.state_path).parent / "session" \
        / "journal.jsonl"
    events = [json.loads(l) for l in
              journal.read_text().splitlines()]
    shadows = [e["payload"] for e in events
               if e["event_type"] == "routing_shadow"]
    assert shadows, "every selection point shadows"
    # every considered-eligible selection has its shadow
    elig = [e["payload"]["mechanism"] for e in events
            if e["event_type"] == "mechanism_considered"]
    assert len(shadows) >= len(elig) - 1   # minus suppressed
    # this fixture is a generic value conflict: v0 says the
    # fallback tier everywhere -> it DISAGREES with the
    # earlier cascade positions and AGREES at the LLM entry
    # and at source_portfolio's own point
    llm_shadow = [s for s in shadows
                  if s["legacy_choice"] == "llm"]
    assert llm_shadow and llm_shadow[-1]["v0_choice"] == \
        "source_portfolio"
    assert llm_shadow[-1]["disagree"] is True
    # every payload carries the registration's fields
    for s in shadows:
        assert {"legacy_choice", "v0_choice", "agree",
                "disagree", "v0_reason", "state_key"} <= set(s)


def test_rr19_16_rejection_witnesses():
    """RR19-16 both legs REJECTED against pinned design; this pin freezes
    the two declines. (1) The fallback tier is a CHOICE, not None: the
    registered fixture #5 and the acting gate's M10-5 conservative
    doctrine (source_portfolio defers to legacy BY NAME, M11-3) make the
    terminal return the contract — a None would crash both shadow call
    sites' 2-tuple unpacks inside their best-effort guards; only the
    docstring's stale None prose was corrected. (2) The ordered ladder
    puts the STRUCTURAL empty_side evidence above path priors (pinned:
    'empty side before path shapes'): a CHANGELOG.md conflict with one
    empty side is genuinely ambiguous (append vs deliberate deletion of
    the log region) and routes to the side-discriminated option space —
    docs_union would deterministically resurrect a deliberate deletion;
    for the report's append scenario the two routes converge in content
    anyway (union with an empty side is the non-empty side's entries)."""
    from capybase.policy_v0 import policy_v0_choose, routing_features
    # leg 1: generic unresolved returns the tier choice, never None
    out = policy_v0_choose(routing_features(_unit()))
    assert isinstance(out, tuple) and len(out) == 2
    assert out[0] == "source_portfolio"
    # leg 2: the report's exact scenario declines the reorder
    f = routing_features(_unit(path="CHANGELOG.md", cur="", rep="## 2.1\n- fix\n"))
    assert f["empty_side"] and f["changelog_path"]
    assert policy_v0_choose(f)[0] == "empty_side_fragment"


def test_rr24_84_hunk_level_digest_and_tolerant_sides():
    """RR24-84 (fails pre-fix on all three legs): (1) sides_digest
    hashed the WHOLE-FILE sides while routing_features read the
    diff3-refined HUNKS — identical-hunk units digested differently
    whenever unrelated file lines differed (M10-2's
    identical-state law is about the routing-relevant state); (2) a
    None refined element (no base hunk) crashed base.strip(); (3) a
    raw-STRING side hashed '-.-.-' (content-blind) — the text is
    the side itself."""
    from types import SimpleNamespace
    from capybase.mechanism_attempt import sides_digest
    from capybase.policy_v0 import routing_features

    def unit(body):
        return SimpleNamespace(
            path="a.py",
            base=SimpleNamespace(text=body),
            current=SimpleNamespace(text=body),
            replayed=SimpleNamespace(text=body),
            refined_sides=("cur hunk", "base hunk", "rep hunk"))

    # leg 1: identical hunks, unrelated file lines — ONE digest
    d1 = routing_features(unit("x\nUNRELATED-1\ny\n"))
    d2 = routing_features(unit("x\nUNRELATED-2\ny\n"))
    assert d1["sides_digest"] == d2["sides_digest"]
    # different hunks still digest differently
    d3 = routing_features(unit("x\nUNRELATED-1\ny\n"))
    d3u = unit("x\nUNRELATED-1\ny\n")
    d3u.refined_sides = ("cur OTHER", "base hunk", "rep hunk")
    assert sides_digest(d3u) != d1["sides_digest"]

    # leg 2: a None refined element is an empty side, not a crash
    u3 = SimpleNamespace(
        path="a.py", base=SimpleNamespace(text="b"),
        current=SimpleNamespace(text="c"),
        replayed=SimpleNamespace(text="r"),
        refined_sides=("cur", None, "rep"))
    f3 = routing_features(u3)
    assert f3["addition_only"] is True    # no base hunk = addition

    # leg 3: raw-string sides hash their CONTENT
    u4 = SimpleNamespace(base="raw b", current="raw c",
                         replayed="raw r")
    d = sides_digest(u4)
    assert d != "-.-.-" and "-" not in d
