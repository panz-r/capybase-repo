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


def _drive(repo, cfg, *, cf=None, client=None):
    saved = {k: os.environ.get(k) for k in
             ("CAPYBASE_REPLAY_PLANNER",
              "CAPYBASE_PATCH_MAP_TRANSPORT",
              "CAPYBASE_COUNTERFACTUAL_SHADOW")}
    os.environ["CAPYBASE_PATCH_MAP_TRANSPORT"] = "0"
    os.environ.pop("CAPYBASE_REPLAY_PLANNER", None)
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


# ---------------- M10-14: uncertainty-driven selection ----------------

def _counts_snapshot(docs_n: int, list_n: int, tmp_path):
    """A real-shape v1 snapshot with the two mechanisms'
    observation counts set (equal ~0.5 rates — EQUIVALENT
    standing, so only n differs)."""
    from capybase.policy_v1 import learn, render_snapshot
    rows = []

    def _add(mech, n, path):
        for i in range(n):
            rows.append({
                "session_id": "s", "seq": len(rows),
                "mechanism": mech, "path": path,
                "outcome": "solved" if i % 2 == 0
                else "declined",
                "progress_delta": 1 if i % 2 == 0 else 0,
                "contribution": "unique_contribution"
                if i % 2 == 0 else "no_effect",
                "wall_ms": 10})

    _add("docs_union", docs_n, "CHANGELOG.md")
    _add("list_union", list_n, "AUTHORS")
    path = tmp_path / f"snap-{docs_n}-{list_n}.json"
    path.write_text(render_snapshot(learn(rows)),
                    encoding="utf-8")
    return path


def _two_list_repo(tmp_path, name) -> Path:
    """TWO identical list conflicts (AUTHORS + CONTRIBUTORS)
    in one replayed commit — two units, two model accepts."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    for fname in ("AUTHORS", "CONTRIBUTORS"):
        (repo / fname).write_text("alice\nbob\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    for fname in ("AUTHORS", "CONTRIBUTORS"):
        (repo / fname).write_text("alice\nbob\ncarol\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "R")
    git(repo, "checkout", "-q", "main")
    for fname in ("AUTHORS", "CONTRIBUTORS"):
        (repo / fname).write_text("alice\nbob\ndave\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")
    return repo


def test_the_poorly_measured_wins_the_slot(tmp_path):
    """THE REGISTRATION'S A: a 3-observation mechanism is
    shadowed over an EQUIVALENT 300-observation one — the
    slot goes where the learner lacks data; the not-shadowed
    carries its reason and count; the ranked list rides the
    journal (the selection is re-derivable)."""
    snap = _counts_snapshot(300, 3, tmp_path)
    repo = _authors_repo(tmp_path, "slot")
    cfg = _witness_cfg(tmp_path)
    cfg.policy_v1_snapshot = str(snap)
    cfg.counterfactual.max_per_acceptance = 1
    r = _drive(repo, cfg)
    assert r.escalated is False
    cf = [e["payload"] for e in _events(r)
          if e["event_type"] == "counterfactual_shadow"][0]
    assert [a["mechanism"] for a in cf["alternatives"]] == [
        "list_union"]
    assert [a["mechanism"]
            for a in cf["not_shadowed"]] == ["docs_union"]
    assert cf["not_shadowed"][0]["reason"] == "slot_limit"
    assert cf["not_shadowed"][0]["n"] == 300
    assert cf["selection"]["ranked"] == [
        {"mechanism": "list_union", "n": 3},
        {"mechanism": "docs_union", "n": 300}]
    # the policy_v1_load rode too (the snapshot is loaded)
    assert any(e["event_type"] == "policy_v1_load"
               for e in _events(r))


def test_raising_counts_flips_the_selection(tmp_path):
    """THE REGISTRATION'S B: the same fixtures with the
    counts RAISED on list_union (3 -> 300) and lowered on
    docs_union — the selection flips to docs_union."""
    snap = _counts_snapshot(3, 300, tmp_path)
    repo = _authors_repo(tmp_path, "flip")
    cfg = _witness_cfg(tmp_path)
    cfg.policy_v1_snapshot = str(snap)
    cfg.counterfactual.max_per_acceptance = 1
    r = _drive(repo, cfg)
    assert r.escalated is False
    cf = [e["payload"] for e in _events(r)
          if e["event_type"] == "counterfactual_shadow"][0]
    assert [a["mechanism"] for a in cf["alternatives"]] == [
        "docs_union"]
    assert [a["mechanism"]
            for a in cf["not_shadowed"]] == ["list_union"]
    assert cf["not_shadowed"][0]["n"] == 300


def test_the_hard_cap_stops_exploration_at_max_uncertainty(tmp_path):
    """THE REGISTRATION'S C: session_cap=1 with NO snapshot
    (every count 0 — MAXIMAL uncertainty, the state that
    demands exploration most) — the FIRST acceptance spends
    the cap's one slot, the SECOND gets nothing; every
    not-shadowed alternative carries session_cap."""
    repo = _two_list_repo(tmp_path, "capped")
    cfg = _witness_cfg(tmp_path)
    # M11-2: the no-snapshot premise is the test's own design — the
    # garbage override keeps it under the shipped default
    cfg.policy_v1_snapshot = str(tmp_path / "no-snapshot.json")
    cfg.counterfactual.session_cap = 1
    r = _drive(repo, cfg)
    assert r.escalated is False
    cfs = [e["payload"] for e in _events(r)
           if e["event_type"] == "counterfactual_shadow"]
    assert len(cfs) == 2, "one shadow event per acceptance"
    first, second = cfs
    # the cap's one slot: whitelist order under the all-zero
    # tie — the cap (not a slot limit) bound it
    assert [a["mechanism"] for a in
            first["alternatives"]] == ["docs_union"]
    assert [x["mechanism"] for x in
            first["not_shadowed"]] == ["list_union"]
    assert first["not_shadowed"][0]["reason"] == "session_cap"
    # the cap is SPENT: the second acceptance shadows nothing
    assert second["alternatives"] == []
    assert {x["reason"] for x in
            second["not_shadowed"]} == {"session_cap"}
    assert len(second["not_shadowed"]) == 2


def test_the_cap_carries_across_acceptances_and_binds(tmp_path):
    """THE CROSS-ACCEPTANCE STATE (the review's live probe):
    max_per=2 + session_cap=3 over TWO acceptances — the
    first keeps both (slot bound), the second keeps ONE with
    the drop reason session_cap (the remaining cap 1 is now
    the TIGHTER bound; the reason names it)."""
    repo = _two_list_repo(tmp_path, "carry")
    cfg = _witness_cfg(tmp_path)
    cfg.policy_v1_snapshot = str(tmp_path / "no-snapshot.json")
    cfg.counterfactual.max_per_acceptance = 2
    cfg.counterfactual.session_cap = 3
    r = _drive(repo, cfg)
    assert r.escalated is False
    cfs = [e["payload"] for e in _events(r)
           if e["event_type"] == "counterfactual_shadow"]
    assert len(cfs) == 2
    first, second = cfs
    assert [a["mechanism"] for a in
            first["alternatives"]] == ["docs_union", "list_union"]
    assert first["not_shadowed"] == []
    assert [a["mechanism"] for a in
            second["alternatives"]] == ["docs_union"]
    assert [(x["mechanism"], x["reason"]) for x in
            second["not_shadowed"]] == [
        ("list_union", "session_cap")]


def test_the_hard_zero_cap(tmp_path):
    """session_cap=0: NOTHING ever shadows (the hard cap at
    zero — exploration forbidden outright), and the event
    still journals the declination with its reason."""
    repo = _authors_repo(tmp_path, "zero")
    cfg = _witness_cfg(tmp_path)
    cfg.counterfactual.session_cap = 0
    r = _drive(repo, cfg)
    assert r.escalated is False
    cfs = [e["payload"] for e in _events(r)
           if e["event_type"] == "counterfactual_shadow"]
    assert len(cfs) == 1
    assert cfs[0]["alternatives"] == []
    assert {x["reason"] for x in
            cfs[0]["not_shadowed"]} == {"session_cap"}
    assert len(cfs[0]["not_shadowed"]) == 2


def test_the_sbcr_direct_accept_fires_the_shadow(tmp_path):
    """S29-374 (S29-368b's recorded gap, probed live): sbcr's
    accept emits candidate_accepted DIRECTLY — the seam never
    saw its acceptances (combination_search solved, via=sbcr
    accepted, ZERO counterfactual events under the switch).
    The one-line call at the direct emitter: the addition
    shape solves through sbcr and the journal carries the
    proposers' rows; the switch off -> nothing; the tree is
    identical either way (the shadow never acts)."""
    from tests.conftest import git

    def _addition_repo(name, tag):
        r = tmp_path / name
        r.mkdir()
        git(r, "init", "-q", "-b", "main")
        (r / "items.txt").write_text("")
        git(r, "add", "-A"); git(r, "commit", "-qm", "S")
        git(r, "checkout", "-q", "-b", "feat")
        (r / "items.txt").write_text(f"c{tag}\nd{tag}\n")
        git(r, "add", "-A"); git(r, "commit", "-qm", "R")
        git(r, "checkout", "-q", "main")
        (r / "items.txt").write_text(f"a{tag}\nb{tag}\n")
        git(r, "add", "-A"); git(r, "commit", "-qm", "T")
        git(r, "checkout", "-q", "feat")
        return r

    repo = _addition_repo("sbcr-on", 1)
    repo_off = _addition_repo("sbcr-off", 1)
    cfg = _config(tmp_path)
    # M11-2: the garbage override isolates the shadow machinery from
    # the shipped default (the selection ordering is not under test)
    cfg.policy_v1_snapshot = str(tmp_path / "no-snapshot.json")
    cfg.features.counterfactual_shadow = True
    r = _drive(repo, cfg, client=_UnionClient())
    evs = _events(r)
    attempts = [(e["payload"]["mechanism"],
                 e["payload"]["outcome"]) for e in evs
                if e["event_type"] == "mechanism_attempt"]
    assert attempts == [("combination_search", "solved")]
    cf = [e["payload"] for e in evs
          if e["event_type"] == "counterfactual_shadow"]
    assert len(cf) == 1
    # RF-957: the via label rides the MECHANISM taxonomy now (the
    # inline shadow call the accept record replaced used the legacy
    # 'combination_search' spelling; the record's own shadow emits the
    # same mechanism name as mechanism_attempt events)
    assert cf[0]["via"] == "sbcr"
    rows = {row["mechanism"]: row["proposal_outcome"]
            for row in cf[0]["alternatives"]}
    # both whitelisted proposers shadowed (the via is not one)
    assert set(rows) == {"docs_union", "list_union"}
    assert all(v in ("would_have_solved", "differs",
                     "no_change", "declined")
               for v in rows.values())
    # the switch off -> the seam silent, the tree unchanged
    cfg_off = _config(tmp_path)
    cfg_off.features.counterfactual_shadow = False
    r_off = _drive(repo_off, cfg_off, client=_UnionClient())
    assert not any(e["event_type"] == "counterfactual_shadow"
                   for e in _events(r_off))
    assert (repo / "items.txt").read_text() \
        == (repo_off / "items.txt").read_text()


def test_the_remaining_direct_emitters_fire_the_shadow(
        tmp_path, monkeypatch):
    """S29-375 (the seam completion): the FIRST coverage note's
    enumeration was incomplete — the mechanical sweep of every
    candidate_accepted site found five more direct emitters in
    neither list (structural_resolve, test_gated_side,
    ordered_splice, block_capture, manual mode) each probed
    live (accepted, ZERO counterfactual events under the
    switch). All five wired; each acceptance now fires exactly
    one counterfactual event with both proposers' rows."""
    from collections import Counter

    from tests.conftest import git
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    from tests.test_block_capture import (
        _FakeClient as _BCClient, _large_modify_delete_unit)
    from tests.test_splice_selection import (
        _config as _os_cfg, _splice_answer, _unit as _os_unit)
    from tests.test_structural_orchestrator import (
        CallCountingClient, _config as _st_cfg,
        _make_disjoint_conflict)
    from tests.test_test_gated_side import (
        _config as _tg_cfg, _make_value_conflict)

    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")
    monkeypatch.setenv("CAPYBASE_PATCH_MAP_TRANSPORT", "0")
    monkeypatch.delenv("CAPYBASE_REPLAY_PLANNER", raising=False)

    def _seed(name):
        r = tmp_path / name
        r.mkdir()
        git(r, "init", "-q", "-b", "main")
        return r

    def _cf(orch):
        return [e.payload for e in orch.journal.read_events()
                if e.event_type == "counterfactual_shadow"]

    def _assert_one(payloads, via):
        assert len(payloads) == 1, via
        assert payloads[0]["via"] == via
        rows = {row["mechanism"]: row["proposal_outcome"]
                for row in payloads[0]["alternatives"]}
        assert set(rows) == {"docs_union", "list_union"}, via

    # structural (RF-957: the mechanism taxonomy; the legacy inline
    # label was 'structural_resolve') — disjoint conflict, no LLM call
    repo = _seed("st")
    _make_disjoint_conflict(repo)
    cfg = _st_cfg(repo)
    cfg.features.counterfactual_shadow = True
    client = CallCountingClient()
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=ResolutionEngine(
            cfg.model, client=client),
        out=lambda *_a, **_k: None)
    orch.run()
    assert client.calls == 0, "structural must own this accept"
    _assert_one(_cf(orch), "structural")

    # test_gated_side — the side picker accepts on the test gate
    repo = _seed("tg")
    _make_value_conflict(repo)
    cfg = _tg_cfg(repo)
    cfg.features.counterfactual_shadow = True
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=ResolutionEngine(
            cfg.model, client=_UnionClient()),
        out=lambda *_a, **_k: None)
    orch.run()
    assert "9090" in (repo / "app.py").read_text()
    _assert_one(_cf(orch), "test_gated_side")

    # block_capture — unit level, the accept_deletion splice
    repo = _seed("bc")
    (repo / "x.txt").write_text("seed\n")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "S")
    orch = _BCOrch(repo, _BCClient("accept_deletion"))
    orch.config.features.counterfactual_shadow = True
    outcome = orch._try_block_capture(
        _large_modify_delete_unit())
    assert outcome is not None and outcome.accepted is not None
    _assert_one(_cf(orch), "block_capture")

    # ordered_splice — the post-failure rescue accepts
    repo = _seed("os")
    (repo / "x.txt").write_text("seed\n")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "S")

    class _OS:
        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            return _splice_answer(messages)

    orch = _os_cfg(repo, _OS())
    orch.config.features.counterfactual_shadow = True
    outcome = orch._resolve_unit(_os_unit(fitness=0.5),
                                 max_retries=0)
    assert outcome.accepted is not None
    _assert_one(_cf(orch), "ordered_splice")

    # manual mode — method level (the human's paste accepts)
    repo = _seed("man")
    (repo / "x.txt").write_text("seed\n")
    git(repo, "add", "-A"); git(repo, "commit", "-qm", "S")
    orch = _BCOrch(repo, _BCClient("accept_deletion"))
    orch.config.features.counterfactual_shadow = True
    unit = _large_modify_delete_unit()
    outcome = orch._apply_manual_resolution(
        unit, unit.replayed.text)
    assert outcome.accepted is not None
    _assert_one(_cf(orch), "manual")
    # S29-375b: manual's accept payload names its mechanism
    # (the label fold keys final contributors on the via)
    acc = [e.payload for e in orch.journal.read_events()
           if e.event_type == "candidate_accepted"]
    assert acc[-1].get("via") == "manual"


def _BCOrch(repo, client):
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    from capybase.resolution_engine import ResolutionEngine
    cfg = Config()
    cfg.tests.required = False
    return Orchestrator(
        cfg, repo=str(repo),
        resolution_engine=ResolutionEngine(cfg.model, client=client),
        out=lambda *_a, **_k: None)


def test_a_shadow_exception_is_inert(tmp_path):
    """S29-379 (the integration audit, §23 — the 'during
    shadow execution' injection row): the shadow call sites
    are best-effort by construction; pinned — a counterfactual
    that RAISES leaves the resolution, the tree, and the
    journal's real classes untouched (fail-open observable,
    never a gate)."""
    from tests.conftest import git
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator
    import shutil as _sh

    repo = _authors_repo(tmp_path, "boom")
    repo_off = tmp_path / "off"
    _sh.copytree(_authors_repo(tmp_path, "seed2"), repo_off)
    cfg = _config(tmp_path)
    cfg.features.counterfactual_shadow = True
    from capybase.orchestrator import Orchestrator as _O
    _orig = _O._counterfactual_shadow

    def _boom(*a, **k):
        raise RuntimeError("shadow exploded (the injection)")

    _O._counterfactual_shadow = _boom
    try:
        r = _drive(repo, cfg, client=_UnionClient())
    finally:
        _O._counterfactual_shadow = _orig
    assert r.escalated is False
    assert not any(e["event_type"] == "counterfactual_shadow"
                   for e in _events(r))
    r_off = _drive(repo_off, _config(tmp_path),
                   client=_UnionClient())
    assert _tree(repo) == _tree(repo_off)


def test_rr19_20_revert_resolution_is_no_change():
    """RR19-20 leg 1 (fails pre-fix): with accepted == base (the human
    resolved the conflict by reverting), a proposal of base matched
    accepted FIRST and returned WOULD_HAVE_SOLVED — a mechanism that
    unconditionally returns base harvested solver credit on exactly the
    revert class (its no-op coincided with the human's revert). NO_CHANGE
    now outranks: credit requires a resolution act. Controls: a proposal
    equal to a NON-base accepted text still solves; the collision-free
    vocabulary (pinned one test up) is unchanged."""
    from capybase.counterfactual import (
        NO_CHANGE, WOULD_HAVE_SOLVED, classify_proposal)
    assert classify_proposal(
        "base", accepted_text="base", base_text="base") == NO_CHANGE
    assert classify_proposal(
        "x", accepted_text="x", base_text="base") == WOULD_HAVE_SOLVED


def test_rr19_20_session_cap_branch_orders_like_ranked_info():
    """RR19-20 leg 2: the session_cap-exhausted branch built not_shadowed
    from the UNRANKED candidates while ranked_info carried the ranked
    order — the journal's not-shadowed list and its re-derivable ranking
    disagreed in order. Both lists now ride the same ranked sequence
    (stable sort: ties keep whitelist order)."""
    from capybase.counterfactual import select_alternatives
    snap = {"mechanisms": {"m_well": {"n": 9}, "m_poor": {"n": 0}}}
    kept, not_shadowed, ranked_info = select_alternatives(
        ["m_well", "m_poor"], snapshot=snap,
        session_cap=0, rows_used=0)
    assert kept == []
    order = [r["mechanism"] for r in ranked_info]
    assert order == ["m_poor", "m_well"]
    assert [n["mechanism"] for n in not_shadowed] == order


def test_rr25_03_newline_resolution_act_is_a_solve_not_no_change():
    """RR25-03 leg 2: _eq strips ONE trailing newline, so a proposal
    that was BYTE-EXACT the accepted resolution was base-equal first
    whenever the resolution act WAS the newline (accepted "x\\n" vs
    base "x") — the byte-perfect solve labeled no_change (and
    shadow_rows stamped it normalized_newline). The byte-exact-accept
    check now gates the tolerance. Both directions pinned: a
    resolution that ADDS the newline and one that REMOVES it; the
    revert class (accepted == base) still refuses credit — the
    docstring's law survives, tolerance or not."""
    from capybase.counterfactual import (
        NO_CHANGE, WOULD_HAVE_SOLVED, classify_proposal)
    # the victims: byte-exact the accepted text, one newline from base
    assert classify_proposal(
        "x\n", accepted_text="x\n", base_text="x") == WOULD_HAVE_SOLVED
    assert classify_proposal(
        "x", accepted_text="x", base_text="x\n") == WOULD_HAVE_SOLVED
    # the revert law: accepted == base — a base proposal (exact or
    # newline-tolerant) harvests nothing
    assert classify_proposal(
        "base", accepted_text="base", base_text="base") == NO_CHANGE
    assert classify_proposal(
        "base\n", accepted_text="base", base_text="base") == NO_CHANGE
    # the tolerance still fires on proposals the acceptance REJECTED
    assert classify_proposal(
        "x", accepted_text="y", base_text="x\n") == NO_CHANGE


def test_rr25_03_unit_texts_mirrors_the_runtime_union_extraction():
    """RR25-03 leg 1 REJECTED (freeze): the report called the
    (refined base, whole-block sides) triple a coordinate bug, but it
    is the RUNTIME unions' own law mirrored — _try_docs_union feeds
    propose_docs_union the _union_hunk_base (whose FIRST precedence is
    diff3_refined["base"], the RR-N-36 hunk-scoped base) with the
    whole-marker-block side texts; the shadow exists to answer what
    the RUNTIME mechanism would have done, so it must see the runtime
    triple. Disproof of the report's mislabel claim, end-to-end: a
    refined changelog unit whose acceptance IS the union's output
    classifies would_have_solved — while the blueprint's whole-FILE
    base (unit.base.text) declines 'side removes existing entries',
    the exact RR-N-36 disease the runtime base law exists to prevent;
    feeding the shadow that triple would report DECLINED for units the
    live mechanism solves. Pinning the mirror and both facts."""
    import types
    from capybase.counterfactual import unit_texts, shadow_rows
    from capybase.docs_union import propose_docs_union
    region = {"base": "v1\n----\n\n- fixed bug\n"}
    unit = types.SimpleNamespace(
        path="docs/CHANGELOG.rst",
        base=types.SimpleNamespace(
            text="proj readme intro\nv1\n----\n\n- fixed bug\ntrailer\n"),
        current=types.SimpleNamespace(
            text="v1\n----\n\n- fixed bug\n- cur adds one\n"),
        replayed=types.SimpleNamespace(
            text="v1\n----\n\n- fixed bug\n- rep adds two\n"),
        structural_metadata={"diff3_refined": region})
    base, cur, rep = unit_texts(unit)
    # the mirror: refined base, whole-block sides (the runtime triple)
    assert base == region["base"]
    assert cur == unit.current.text and rep == unit.replayed.text
    # end-to-end: the union over the runtime triple IS the acceptance
    r = propose_docs_union(unit.path, base, cur, rep)
    assert r.text == ("v1\n----\n\n- fixed bug\n- cur adds one\n"
                      "- rep adds two\n")
    rows = shadow_rows(unit, via="plain_llm", accepted_text=r.text,
                       alternatives=["docs_union"])
    assert rows[0]["proposal_outcome"] == "would_have_solved"
    # the rejected blueprint: whole-file base declines (RR-N-36 disease)
    r_bp = propose_docs_union(unit.path, unit.base.text, cur, rep)
    assert r_bp.text is None
    assert "side removes existing entries" in r_bp.reason
