"""M10-13 (S29-355's registration): the CHEAP COUNTERFACTUAL
SHADOW pins — what the whitelisted pure proposers WOULD HAVE
PROPOSED against each acceptance, journaled, never affecting
the real candidate.

THE WITNESS CLASS (the path-disjointness fact, recorded in
the module): docs_union and list_union gate on disjoint path
classes, so the live would_have_solved witness is a MODEL
acceptance exactly equal to a (config-off) proposer's output
— the enable-it cost signal: "the deterministic would have
covered what the model did".
"""

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

from tests.conftest import git

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine

from tests.test_adaptive_routing import (
    _Client, _authors_repo, _config, _events, _tree)

# THE GRANULARITY FACT (the debug loop's find): marker-block
# units carry only the DIVERGENT lines (base '', current
# 'dave', replayed 'carol') — the proposers answer at that
# granularity (and normalize additions to sorted order:
# 'carol\ndave\n'), while a model may answer with the whole
# block plus context. The witness therefore has the model
# answer at MARKER-BLOCK granularity, byte-equal to the
# proposer's output.
UNION_BLOCK = "carol\ndave\n"


class _UnionClient(_Client):
    """The model returns EXACTLY the proposer's union."""
    answer = UNION_BLOCK


class _SwappedClient(_Client):
    """The model returns the union's lines in a wrong order."""
    answer = "dave\ncarol\n"


def _drive(repo, cfg, *, routing="1", cf=None, client=None):
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_ADAPTIVE_ROUTING",
              "CAPYBASE_COUNTERFACTUAL_SHADOW")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
    os.environ["CAPYBASE_ADAPTIVE_ROUTING"] = routing
    os.environ.pop("CAPYBASE_COUNTERFACTUAL_SHADOW", None)
    if cf in ("0", "1"):
        os.environ["CAPYBASE_COUNTERFACTUAL_SHADOW"] = cf
    try:
        return run_candidate_rebase(
            cfg, repo, "main",
            resolution_engine=ResolutionEngine(
                cfg.model, client=client or _UnionClient()))
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _witness_cfg(tmp_path) -> Config:
    """The witness config: list_union config-OFF (the model
    must win for the counterfactual to matter), combination
    search off, everything else the harness default."""
    cfg = _config(tmp_path)
    cfg.future.enable_list_union = False
    cfg.features.combination_search = False
    cfg.features.counterfactual_shadow = True
    return cfg


# ---------------- module-level pins ----------------

def test_the_classification_vocabulary():
    from capybase.counterfactual import (
        DECLINED, DIFFERS, NO_CHANGE, WOULD_HAVE_SOLVED,
        classify_proposal)
    assert classify_proposal(
        None, accepted_text="a", base_text="b") == DECLINED
    assert classify_proposal(
        "a", accepted_text="a", base_text="b") \
        == WOULD_HAVE_SOLVED
    assert classify_proposal(
        "b", accepted_text="a", base_text="b") == NO_CHANGE
    assert classify_proposal(
        "c", accepted_text="a", base_text="b") == DIFFERS


def test_shadow_rows_are_pure_and_shape_honest():
    """B's rows carry the outcome vocabulary, the decline's
    reason, the proposal's digest — and the unit is
    untouched (the rollback-by-construction pin)."""
    from capybase.counterfactual import shadow_rows
    unit = SimpleNamespace(
        unit_id="u", path="AUTHORS",
        base=SimpleNamespace(text="alice\nbob\n"),
        current=SimpleNamespace(text="alice\nbob\ncarol\n"),
        replayed=SimpleNamespace(text="alice\nbob\ndave\n"),
        structural_metadata={})
    before = (unit.base.text, unit.current.text,
              unit.replayed.text, dict(unit.structural_metadata))
    rows = shadow_rows(unit, via="plain_llm",
                       accepted_text="alice\nbob\ncarol\ndave\n",
                       alternatives=["docs_union",
                                     "list_union"])
    assert (unit.base.text, unit.current.text,
            unit.replayed.text,
            unit.structural_metadata) == before
    by = {r["mechanism"]: r for r in rows}
    # docs_union declines on a non-changelog path, reason named
    assert by["docs_union"]["proposal_outcome"] == "declined"
    assert by["docs_union"]["reason"]
    assert "proposal_digest" not in by["docs_union"]
    # list_union proposes EXACTLY the acceptance -> the cover
    assert by["list_union"]["proposal_outcome"] \
        == "would_have_solved"
    assert len(by["list_union"]["proposal_digest"]) == 16


# ---------------- live pins ----------------

def test_the_live_would_have_solved_witness(tmp_path):
    """THE COST SIGNAL, live: the model's acceptance on a
    list file (the deterministic config-off) is EXACTLY the
    union — the journal carries what-list_union-would-have-
    done, and the fold derives REDUNDANT for the model's
    attempt (the registration's complete-when)."""
    repo = _authors_repo(tmp_path, "witness")
    r = _drive(repo, _witness_cfg(tmp_path))
    assert r.escalated is False
    evs = _events(r)
    cfs = [e["payload"] for e in evs
           if e["event_type"] == "counterfactual_shadow"]
    assert cfs, "the shadow must fire on the model acceptance"
    cf = cfs[0]
    assert cf["via"] == "plain_llm"
    assert cf["state_key"]
    by = {a["mechanism"]: a for a in cf["alternatives"]}
    assert by["docs_union"]["proposal_outcome"] == "declined"
    assert by["list_union"]["proposal_outcome"] \
        == "would_have_solved"
    # the equality held across the ONE-newline normalization
    # (the block-granularity seam) — named in the row, never
    # silent
    assert by["list_union"]["normalized_newline"] is True
    # the labels: the model's attempt is REDUNDANT (the
    # config-off deterministic provably covered it); the
    # docs_union decline is no_effect — from the REAL journal
    from capybase.contribution_labels import fold_contributions
    journal = Path(r.state_path).parent / "session"
    rows = fold_contributions([journal])["rows"]
    lab = {(row["mechanism"]): row["contribution"]
           for row in rows}
    assert lab["llm"] == "redundant"
    assert lab["docs_union"] == "no_effect"


def test_the_differs_witness(tmp_path):
    """The model's acceptance that is NOT any proposer's
    output: differs (never laundered into solved), the label
    stays unique — nothing provably covered it."""
    repo = _authors_repo(tmp_path, "differs")
    r = _drive(repo, _witness_cfg(tmp_path),
               client=_SwappedClient())
    assert r.escalated is False
    evs = _events(r)
    cf = [e["payload"] for e in evs
          if e["event_type"] == "counterfactual_shadow"][0]
    by = {a["mechanism"]: a for a in cf["alternatives"]}
    assert by["list_union"]["proposal_outcome"] == "differs"
    from capybase.contribution_labels import fold_contributions
    journal = Path(r.state_path).parent / "session"
    rows = fold_contributions([journal])["rows"]
    lab = {row["mechanism"]: row["contribution"]
           for row in rows}
    assert lab["llm"] == "unique_contribution"


def test_tree_parity_and_zero_work(tmp_path):
    """THE NEVER-AFFECTS PROOF: shadow ON vs OFF on the
    identical fixture — identical trees, identical attempts
    (mechanisms, outcomes, AND the per-attempt cost
    counters), and the event-type multiset differs by
    EXACTLY the counterfactual_shadow events (the shadow is
    the only difference; no validator, no model call, no
    acceptance rides it)."""
    import shutil
    repo_on = _authors_repo(tmp_path, "on")
    repo_off = _authors_repo(tmp_path, "off")
    cfg = _witness_cfg(tmp_path)
    r_on = _drive(repo_on, cfg, cf="1")
    r_off = _drive(repo_off, cfg, cf="0")
    assert r_on.escalated is False
    assert r_off.escalated is False
    assert _tree(repo_on) == _tree(repo_off)

    def _attempts(report):
        return [(e["payload"]["mechanism"],
                 e["payload"]["outcome"],
                 e["payload"]["model_calls"],
                 e["payload"]["validation_calls"])
                for e in _events(report)
                if e["event_type"] == "mechanism_attempt"]

    assert _attempts(r_on) == _attempts(r_off)

    on_types = Counter(e["event_type"] for e in _events(r_on))
    off_types = Counter(e["event_type"] for e in _events(r_off))
    assert on_types - off_types == Counter(
        {"counterfactual_shadow":
         on_types["counterfactual_shadow"]})
    assert off_types - on_types == Counter()
    assert on_types["counterfactual_shadow"] > 0


def test_sabotaged_b_cannot_change_the_tree(tmp_path, monkeypatch):
    """B's result PROVABLY cannot leak: a sabotaged proposer
    returning garbage journals a differs row and changes
    nothing — the tree is byte-identical to the clean run."""
    import shutil
    from capybase import counterfactual as cf_mod
    repo_s = _authors_repo(tmp_path, "sabotaged")
    repo_c = _authors_repo(tmp_path, "clean")
    cfg = _witness_cfg(tmp_path)

    def _sabotage(path, base, current, replayed):
        return SimpleNamespace(text="SABOTAGE", reason=None)

    monkeypatch.setitem(cf_mod.PROPOSERS, "list_union",
                        _sabotage)
    r_s = _drive(repo_s, cfg, cf="1")
    monkeypatch.undo()
    r_c = _drive(repo_c, cfg, cf="1")
    assert r_s.escalated is False
    assert r_c.escalated is False
    assert _tree(repo_s) == _tree(repo_c)
    cfs = [e["payload"] for e in _events(r_s)
           if e["event_type"] == "counterfactual_shadow"]
    by = {a["mechanism"]: a for a in cfs[0]["alternatives"]}
    assert by["list_union"]["proposal_outcome"] == "differs"
    assert by["list_union"]["proposal_digest"]


def test_the_env_matrix(tmp_path):
    """The one-switch A/B (the RP16 pattern): env=1 forces
    the shadow over a config-off; env=0 forces it off over a
    config-on; the untouched default is off."""
    # config off, env 1 -> on
    repo = _authors_repo(tmp_path, "env1")
    cfg = _witness_cfg(tmp_path)
    cfg.features.counterfactual_shadow = False
    r = _drive(repo, cfg, cf="1")
    assert any(e["event_type"] == "counterfactual_shadow"
               for e in _events(r))
    # config on, env 0 -> off
    repo2 = _authors_repo(tmp_path, "env0")
    cfg2 = _witness_cfg(tmp_path)
    cfg2.features.counterfactual_shadow = True
    r2 = _drive(repo2, cfg2, cf="0")
    assert not any(e["event_type"] == "counterfactual_shadow"
                   for e in _events(r2))
    # default (config off, no env) -> off
    repo3 = _authors_repo(tmp_path, "default")
    cfg3 = _witness_cfg(tmp_path)
    cfg3.features.counterfactual_shadow = False
    r3 = _drive(repo3, cfg3)
    assert not any(e["event_type"] == "counterfactual_shadow"
                   for e in _events(r3))


def test_config_on_without_env(tmp_path):
    """The config flag alone enables it (the eval harness's
    own posture — no env needed)."""
    repo = _authors_repo(tmp_path, "cfgon")
    cfg = _witness_cfg(tmp_path)
    cfg.features.counterfactual_shadow = True
    r = _drive(repo, cfg)
    assert any(e["event_type"] == "counterfactual_shadow"
               for e in _events(r))
