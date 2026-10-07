"""P71 (S29-253's M6-D): CALIBRATION BY REPAIR SUBTASK — the five
probes, the profile, the routing floors, and the ladder/chooser
routing. OPT-IN (CAPYBASE_REPAIR_CALIBRATION=1): the default-off
never spends probe calls."""

from __future__ import annotations

import json

import pytest

from capybase.repair_calibration import (
    PROBE_FLOOR,
    RepairProfile,
    probe_repair_profile,
)


class _Scripted:
    """Answers by substring match; unmatched asks get garbage."""

    def __init__(self, answers: dict[str, str]):
        self.answers = answers
        self.asked: list[str] = []

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        prompt = messages[-1]["content"] if messages else ""
        self.asked.append(prompt)
        for key, text in self.answers.items():
            if key in prompt:
                return type("R", (), {"text": text})()
        return type("R", (), {"text": "not json"})()


class _Raising:
    def complete(self, *a, **k):
        raise RuntimeError("the endpoint is down")


GOOD = _Scripted({
    'Which fruit is red': '{"choice": 1}',
    '{"ok": true}': '{"ok": true}',
    'stale call must be renamed': json.dumps({
        "kind": "UPDATE_CALL", "file": "shapes.py",
        "old_call": "legacy_circle_area(r)",
        "new_call": "modern_circle_area(r)", "rationale": "x"}),
    'Quote-and-replace': json.dumps({
        "kind": "REPLACE_REGION", "old_text": "    return host",
        "new_text": "    return h"}),
    'Two files each need one fix': json.dumps({"operations": [
        {"kind": "REPLACE_REGION", "file": "a.py",
         "old_text": "alpha = 1", "new_text": "alpha = 10"},
        {"kind": "REPLACE_REGION", "file": "b.py",
         "old_text": "beta = 2", "new_text": "beta = 20"}]}),
})


def test_a_capable_endpoint_scores_full():
    profile = probe_repair_profile(GOOD, "fake")
    assert profile.as_dict() == {
        "candidate_selection": 1.0, "strict_json": 1.0,
        "typed_plan": 1.0, "exact_span": 1.0,
        "multi_edit_atomic": 1.0}
    assert all(profile.routing().values())


def test_a_broken_endpoint_scores_zero_and_never_raises():
    profile = probe_repair_profile(_Raising(), "fake")
    assert all(v == 0.0 for v in profile.as_dict().values())
    routing = profile.routing()
    assert routing["freeform"] is True          # no prerequisite
    assert not any(routing[k] for k in
                   ("chooser", "template_fill", "typed_plan",
                    "replace_region"))


def test_routing_floors():
    """The floor comparison is >=: exactly at the floor passes, just
    under fails; freeform is unconditional."""
    at = RepairProfile(0.5, 0.5, 0.5, 0.5, 0.5)
    assert all(at.routing().values())
    under = RepairProfile(0.49, 0.0, 0.0, 0.0, 0.0)
    r = under.routing()
    assert r["chooser"] is False and r["freeform"] is True
    assert PROBE_FLOOR == 0.5


def test_partial_capability_routes_selectively():
    """A strict-JSON-only failure disables the fill rung but keeps the
    typed/exact rungs — capability is not one scalar."""
    client = _Scripted({
        'Which fruit is red': '{"choice": 1}',
        'stale call must be renamed': json.dumps({
            "kind": "UPDATE_CALL", "file": "s.py",
            "old_call": "legacy_circle_area(r)",
            "new_call": "modern_circle_area(r)", "rationale": "x"}),
        'Quote-and-replace': json.dumps({
            "kind": "REPLACE_REGION", "old_text": "    return host",
            "new_text": "    return h"}),
        'Two files each need one fix': json.dumps({"operations": [
            {"kind": "REPLACE_REGION", "file": "a.py",
             "old_text": "alpha = 1", "new_text": "alpha = 10"},
            {"kind": "REPLACE_REGION", "file": "b.py",
             "old_text": "beta = 2", "new_text": "beta = 20"}]}),
        # the strict-JSON probe gets garbage
        '{"ok": true}': 'I cannot answer that',
    })
    profile = probe_repair_profile(client, "fake")
    assert profile.strict_json == 0.0
    r = profile.routing()
    assert r["template_fill"] is False
    assert r["typed_plan"] is True and r["chooser"] is True


def test_trials_average():
    """trials>1 averages: one pass in two trials scores 0.5."""
    class _Flaky:
        def __init__(self):
            self.n = 0

        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            prompt = messages[-1]["content"]
            self.n += 1
            if '{"ok": true}' in prompt:
                # pass on the first trial only... but each subtask
                # probes its own trials; the flakiness must be per
                # call: fail every second strict-json ask
                ok = self.n % 2 == 1
                return type("R", (), {"text": '{"ok": true}'
                                      if ok else 'no'})()
            return type("R", (), {"text": '{"ok": true}'})()

    profile = probe_repair_profile(_Flaky(), "fake",
                                   trials=2)
    assert profile.strict_json == 0.5


def test_the_ladder_routes_by_the_profile(tmp_path, monkeypatch):
    """End to end: a profile that fails typed_plan and exact_span but
    passes the rest — the ladder skips rungs 3 and 4 (two asks, not
    three) and the fill rung runs first."""
    monkeypatch.setenv("CAPYBASE_REPAIR_CALIBRATION", "1")
    from tests.test_model_ladder import (_RecordingClient, _orch,
                                         _shape)
    # the calibration answers (matched by substring) + the repair
    # ask's answer
    client = _RecordingClient([
        # rung 2 makes NO ask (no fill-needing family); rungs 3/4 are
        # skipped by the profile; rung 5 consumes this one answer
        json.dumps({"kind": "FREEFORM", "file": "caller.py",
                    "code": "out = connect('h', 8080)\n",
                    "rationale": "x"}),
    ])
    scripted = {
        'Which fruit is red': '{"choice": 1}',
        '{"ok": true}': '{"ok": true}',
        'stale call must be renamed': 'garbage {',
        'Quote-and-replace': 'garbage {',
        'Two files each need one fix': json.dumps({"operations": [
            {"kind": "REPLACE_REGION", "file": "a.py",
             "old_text": "alpha = 1", "new_text": "alpha = 10"},
            {"kind": "REPLACE_REGION", "file": "b.py",
             "old_text": "beta = 2", "new_text": "beta = 20"}]}),
    }
    inner = _Scripted(scripted)
    client.complete = inner.complete  # the probe sees the scripted asks
    # the repair ask must NOT be answered by the probe table: wrap
    def complete(messages, *, model, temperature, max_tokens,
                 json_mode):
        prompt = messages[-1]["content"] if messages else ""
        if "NOT a re-merge" in prompt:
            client.prompts.append(prompt)   # the recorder bypassed
            return (type("R", (), {"text": client.answers.pop(0)})
                    if client.answers else
                    type("R", (), {"text": "not json"}))()
        return inner.complete(messages, model=model,
                              temperature=temperature,
                              max_tokens=max_tokens,
                              json_mode=json_mode)
    client.complete = complete

    g, cluster, diags, texts, targets = _shape()
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_FREEFORM"
    # rungs 3 and 4 were SKIPPED (the profile failed their probes):
    # exactly TWO repair asks would be wrong — the fill rung needs a
    # fill-needing family (absent here), so the ladder went straight
    # to rung 5: ONE repair ask.
    repair_asks = [p for p in client.prompts
                   if "NOT a re-merge" in p]
    assert len(repair_asks) == 1
    # the calibration probe asks happened exactly once (cached)
    assert sum(1 for p in inner.asked
               if 'Which fruit is red' in p) == 1


def test_default_off_never_probes(tmp_path, monkeypatch):
    """Without the env, the ladder runs every rung and ZERO probe asks
    happen (the scripted test clients' budgets stay intact)."""
    monkeypatch.delenv("CAPYBASE_REPAIR_CALIBRATION", raising=False)
    from tests.test_model_ladder import (_RecordingClient, _orch,
                                         _shape)
    g, cluster, diags, texts, targets = _shape()
    client = _RecordingClient([json.dumps({
        "kind": "REPLACE_REGION", "file": "caller.py",
        "old_text": "connect('h')", "new_text": "connect('h', 8080)",
        "rationale": "x"})])
    orch = _orch(tmp_path, client)
    apps = orch._causal_model_repair(cluster, g, diags, texts, targets)
    assert len(apps) == 1
    assert len(client.prompts) == 1    # the repair ask only
    profile, routing = orch._repair_calibration()
    assert profile is None and routing is None
