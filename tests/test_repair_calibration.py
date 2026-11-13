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
    # (RR51-09 §5.1: a `client.complete = inner.complete` binding here
    # was DEAD — overwritten by the wrapper below before any call; the
    # wrapper delegates to inner.complete directly. Removed: the dead
    # binding invited "restoring" the probe table onto the repair ask,
    # breaking the probe/repair isolation this test exists to pin.)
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


# ---------------- M10-15: task order by calibration ----------------

def _profile_json(*, sel=0.9, strict=0.6, typed=0.7, span=0.9,
                  multi=0.5):
    return json.dumps({
        "candidate_selection": sel, "strict_json": strict,
        "typed_plan": typed, "exact_span": span,
        "multi_edit_atomic": multi})


_REPLACE_ANSWER = json.dumps({
    "kind": "REPLACE_REGION", "file": "caller.py",
    "old_text": "connect('h')", "new_text": "connect('h', 8080)",
    "rationale": "the new port"})


def _recording_orch(tmp_path, answers):
    from tests.test_model_ladder import _RecordingClient, _orch
    client = _RecordingClient(list(answers))
    return _orch(tmp_path, client), client


def _journal_recorder(orch):
    events = []
    orig = orch.journal.emit

    def rec(et, payload, **kw):
        events.append((et, payload))
        return orig(et, payload, **kw)

    orch.journal.emit = rec
    return events


def test_the_strongest_rung_asks_first(tmp_path, monkeypatch):
    """M10-15's core witness: ALL rungs above the floor (no
    gating — only the ORDER differs), span strongest -> the
    REPLACE_REGION ask happens FIRST and wins: ONE repair ask
    (the legacy order would burn one typed ask first), the
    model_task_order event rides with its ranking, and ZERO
    probe asks happen (the injected profile skips probing)."""
    monkeypatch.setenv("CAPYBASE_REPAIR_CALIBRATION",
                       _profile_json(strict=0.6, typed=0.7,
                                     span=0.9))
    from tests.test_model_ladder import _shape
    g, cluster, diags, texts, targets = _shape()
    orch, client = _recording_orch(tmp_path, [_REPLACE_ANSWER])
    events = _journal_recorder(orch)
    apps = orch._causal_model_repair(cluster, g, diags, texts,
                                     targets)
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_REPLACE_REGION"
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    assert len(asks) == 1                       # span ran FIRST
    # the rung-4 ask's own note (REPLACE_REGION only, VERBATIM
    # quoting) — NOT rung 3's ("FREEFORM is NOT available")
    assert "VERBATIM" in asks[0]
    assert "FREEFORM is NOT available" not in asks[0]
    assert not any("Which fruit" in p or "Quote-and-replace" in p
                   for p in client.prompts)     # no probes
    order_events = [p for et, p in events
                    if et == "model_task_order"]
    assert order_events and order_events[0]["source"] == \
        "calibration"
    assert order_events[0]["ordered"] == [
        "replace_region", "typed_plan", "template_fill"]
    assert [r["score"] for r in
            order_events[0]["ranking"]] == [0.9, 0.7, 0.6]


def test_the_order_flips_with_the_profile(tmp_path, monkeypatch):
    """Two synthetic profiles -> different orderings: typed
    strongest -> the TYPED ask happens first (its UPDATE_CALL
    vocabulary), declines the REPLACE answer, and the second
    ask (the span rung) applies it — TWO asks, same result."""
    monkeypatch.setenv("CAPYBASE_REPAIR_CALIBRATION",
                       _profile_json(strict=0.6, typed=0.9,
                                     span=0.7))
    from tests.test_model_ladder import _shape
    g, cluster, diags, texts, targets = _shape()
    orch, client = _recording_orch(
        tmp_path, [_REPLACE_ANSWER, _REPLACE_ANSWER])
    events = _journal_recorder(orch)
    apps = orch._causal_model_repair(cluster, g, diags, texts,
                                     targets)
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_REPLACE_REGION"
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    # REPLACE_REGION is IN the typed vocabulary, so the typed
    # rung accepts it directly: ONE ask, and its note is
    # rung 3's ("FREEFORM is NOT available") — the typed rung
    # ran FIRST (under span-first it is rung 4's VERBATIM ask)
    assert len(asks) == 1
    assert "FREEFORM is NOT available" in asks[0]
    order_events = [p for et, p in events
                    if et == "model_task_order"]
    assert order_events[0]["ordered"] == [
        "typed_plan", "replace_region", "template_fill"]


def test_a_constrained_decline_still_reaches_freeform(
        tmp_path, monkeypatch):
    """Every synthesis subtask below the floor (the routing
    gates them all off) — the walk still reaches FREE SYNTHESIS
    (structurally last, always allowed) with ONE ask, and the
    ordering event still rides (the ordered list names rungs
    the gates then skip)."""
    monkeypatch.setenv("CAPYBASE_REPAIR_CALIBRATION",
                       _profile_json(strict=0.2, typed=0.2,
                                     span=0.2))
    from tests.test_model_ladder import _shape
    g, cluster, diags, texts, targets = _shape()
    orch, client = _recording_orch(tmp_path, [json.dumps({
        "kind": "FREEFORM", "file": "caller.py",
        "code": "out = connect('h', 8080)\n",
        "rationale": "x"})])
    events = _journal_recorder(orch)
    apps = orch._causal_model_repair(cluster, g, diags, texts,
                                     targets)
    assert len(apps) == 1
    assert apps[0].mechanism == "typed_FREEFORM"
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    assert len(asks) == 1                        # freeform only
    assert any(et == "model_task_order" for et, _ in events)


def test_ordering_only_never_acceptance_authority(
        tmp_path, monkeypatch):
    """The SAME answer under BOTH orderings produces the
    IDENTICAL application (same mechanism, same operations)
    — calibration changed the ask order and nothing else:
    the rung numbering, guards, and fall-through are
    unchanged."""
    from tests.test_model_ladder import _shape
    results = []
    for prof in (_profile_json(strict=0.6, typed=0.7, span=0.9),
                 _profile_json(strict=0.6, typed=0.9, span=0.7)):
        monkeypatch.setenv("CAPYBASE_REPAIR_CALIBRATION", prof)
        g, cluster, diags, texts, targets = _shape()
        orch, client = _recording_orch(
            tmp_path, [_REPLACE_ANSWER, _REPLACE_ANSWER])
        apps = orch._causal_model_repair(cluster, g, diags,
                                         texts, targets)
        results.append((apps[0].mechanism, apps[0].file,
                        apps[0].new_text, apps[0].rewrites,
                        apps[0].changed_lines))
    assert results[0] == results[1]
    # NOTE: under both orders the first-asked synthesis rung
    # accepts the REPLACE answer, so the ASK COUNT is 1 in
    # both — the differing rung is proven by each witness's
    # note marker above; here the APPLICATION is the claim


def test_the_module_ordering_rules(tmp_path):
    """order_rungs: strongest first; TIES keep the legacy
    ladder order (deterministic); freeform and the chooser
    are NEVER in the ordering (freeform structurally last,
    selection dataflow-first — the recorded interpretation)."""
    from capybase.repair_calibration import (
        RepairProfile, SYNTHESIS_RUNGS, order_rungs,
        profile_from_json)
    assert SYNTHESIS_RUNGS == ("template_fill", "typed_plan",
                               "replace_region")
    ties = RepairProfile(0.1, 0.5, 0.5, 0.9, 0.5)
    ordered, ranking = order_rungs(ties)
    assert ordered == ("replace_region", "template_fill",
                       "typed_plan")   # the tie keeps legacy
    assert [r["score"] for r in ranking] == [0.9, 0.5, 0.5]
    assert "freeform" not in ordered and "chooser" not in ordered
    # the two-profile flip, module level
    a, _ = order_rungs(RepairProfile(0.1, 0.6, 0.7, 0.9, 0.5))
    b, _ = order_rungs(RepairProfile(0.1, 0.6, 0.9, 0.7, 0.5))
    assert a != b
    # the injection seam: full shape loads, partial refuses
    assert profile_from_json(_profile_json()) is not None
    assert profile_from_json('{"typed_plan": 0.5}') is None


def test_the_garbled_injection_declines_observably(
        tmp_path, monkeypatch):
    """A non-'1', non-JSON env value: the decline is JOURNALED
    (never a silent fail-open) and the ladder runs the legacy
    order (every rung ungated)."""
    monkeypatch.setenv("CAPYBASE_REPAIR_CALIBRATION",
                       "not-json-at-all")
    from tests.test_model_ladder import _shape
    g, cluster, diags, texts, targets = _shape()
    orch, client = _recording_orch(tmp_path, [
        _REPLACE_ANSWER, _REPLACE_ANSWER])
    events = _journal_recorder(orch)
    apps = orch._causal_model_repair(cluster, g, diags, texts,
                                     targets)
    assert len(apps) == 1
    # legacy order: the typed rung asks first (REPLACE_REGION
    # is in its vocabulary, so it accepts immediately)
    asks = [p for p in client.prompts if "NOT a re-merge" in p]
    assert len(asks) == 1
    assert "FREEFORM is NOT available" in asks[0]
    declines = [p for et, p in events
                if et == "causal_repair_calibration"]
    assert declines == [{"source": "injected", "loaded": False,
                         "error": "unparseable profile JSON"}]
    assert not any(et == "model_task_order"
                   for et, _ in events)


def test_the_injection_is_strict_not_coercing():
    """THE REVIEW'S LIVE PROBE, pinned: bools (the int-subclass
    law — true laundered into 1.0), numeric strings, an
    out-of-range 7.5, a negative, and NaN (float() accepts it;
    every comparison becomes a lie) ALL loaded through the
    coercing reader — now every one is REFUSED. Honest integer
    scores (0 and 1 — as real probes write them, passes over
    trials) still load."""
    from capybase.repair_calibration import profile_from_json
    base = ('"strict_json": 0.5, "typed_plan": 0.5, '
            '"exact_span": 0.5, "multi_edit_atomic": 0.5}')
    for garbled in ("true", '"0.9"', "7.5", "-0.5", "NaN"):
        assert profile_from_json(
            '{"candidate_selection": ' + garbled
            + ", " + base + "}") is None, garbled
    honest = profile_from_json(
        '{"candidate_selection": 1, "strict_json": 0, '
        '"typed_plan": 1, "exact_span": 0, '
        '"multi_edit_atomic": 1}')
    assert honest is not None
    assert honest.candidate_selection == 1


def test_rr19_57_exact_span_demands_a_complete_line():
    """RR19-57 (fails pre-fix): the probe's own instruction — 'copy ONE
    line of the snippet VERBATIM' — defines the pass bar, but the check
    was substring containment: '' / ' ' / '\\n' / 'f' / 'return' all
    PASSED (a model that quoted nothing scored exact_span 1.0 and
    routing sent real repairs to replace_region, where empty old_texts
    corrupt source), and a MISSING old_text key raised TypeError (None
    in str). A complete verbatim line (stripped, for trailing-whitespace
    variance) is now required."""
    from capybase.repair_calibration import _probe_exact_span

    class _C:
        def __init__(self, payload):
            self._p = payload
        def complete(self, *a, **k):
            class _R:
                text = self._p
                raw = {}
            return _R()

    def _probe(old_text):
        payload = ('{"kind": "REPLACE_REGION", "old_text": '
                   + (f'"{old_text}"' if old_text is not None else 'null')
                   + ', "new_text": "    return h"}')
        return _probe_exact_span(_C(payload), "m")

    # the pass bar: a complete verbatim line (indent variance tolerated)
    assert _probe("def f(h):") is True
    assert _probe("    return host") is True
    # the substring class that used to pass
    assert _probe("") is False
    assert _probe(" ") is False
    assert _probe("\\n") is False
    assert _probe("f") is False
    assert _probe("return") is False
    # the missing/null key (TypeError pre-fix)
    assert _probe(None) is False


def test_rr25_18_content_aware_probes_and_trials_intake():
    """RR25-18 (probes verbatim: a response carrying only
    kind/file — no old_text, no new_text — scored multi_edit
    1.0; exact_span passed with no new_text at all; trials=0
    clamped UP to 1 and burned five live completions; routing()
    never referenced the fifth probed subtask). The probes verify
    the CONTENT the prompt names (per-file before/after), the
    replacement text must exist, trials validates its intake,
    and multi_edit_atomic is routed."""
    import pytest

    from capybase.repair_calibration import (
        _probe_exact_span, _probe_multi_edit, probe_repair_profile)

    class Echo:
        def __init__(self, text_fn):
            self.calls = 0
            self._fn = text_fn
        def complete(self, **kw):
            self.calls += 1
            class R: pass
            r = R()
            r.text = self._fn(kw["messages"][0]["content"])
            return r

    blind = Echo(lambda c:
        '{"operations": [{"kind": "REPLACE_REGION", "file": "a.py"},'
        ' {"kind": "REPLACE_REGION", "file": "b.py"}]}'
        if "operations" in c else
        '{"kind": "REPLACE_REGION", "old_text": "def f(h):"}')
    assert _probe_multi_edit(blind, "m") is False
    assert _probe_exact_span(blind, "m") is False
    # placeholder echo refused
    ph = Echo(lambda c:
        '{"operations": [{"kind": "REPLACE_REGION", "file": "a.py",'
        ' "old_text": "...", "new_text": "..."},'
        ' {"kind": "REPLACE_REGION", "file": "b.py",'
        ' "old_text": "...", "new_text": "..."}]}' if "operations" in c
        else '{"kind": "REPLACE_REGION", "old_text": "def f(h):",'
             ' "new_text": ""}')
    assert _probe_multi_edit(ph, "m") is False
    assert _probe_exact_span(ph, "m") is False
    # swapped file contents refused
    sw = Echo(lambda c:
        '{"operations": [{"kind": "REPLACE_REGION", "file": "a.py",'
        ' "old_text": "beta = 2", "new_text": "beta = 20"},'
        ' {"kind": "REPLACE_REGION", "file": "b.py",'
        ' "old_text": "alpha = 1", "new_text": "alpha = 10"}]}')
    assert _probe_multi_edit(sw, "m") is False
    # the honest answer passes
    ok = Echo(lambda c:
        '{"operations": [{"kind": "REPLACE_REGION", "file": "a.py",'
        ' "old_text": "alpha = 1", "new_text": "alpha = 10"},'
        ' {"kind": "REPLACE_REGION", "file": "b.py",'
        ' "old_text": "beta = 2", "new_text": "beta = 20"}]}'
        if "operations" in c else
        '{"kind": "REPLACE_REGION", "old_text": "def f(h):",'
        ' "new_text": "    return h"}')
    assert _probe_multi_edit(ok, "m") is True
    assert _probe_exact_span(ok, "m") is True
    # trials intake: zero/bool refuse instead of burning calls
    for bad in (0, -1, True, False, 2.0):
        with pytest.raises(ValueError, match="positive integer"):
            probe_repair_profile(Echo(lambda c: "{}"), "m",
                                 trials=bad)
    # the fifth subtask is PROBED and SCORED (the telemetry surface);
    # MOVED-LAW PIN (RR35-16): its routing KEY is deleted — the
    # RR25-18 comment had documented "consulted by nothing" for two
    # rounds; a routing verdict with no consumer is not a contract.
    # The key returns the day a rung guard consumes it.
    prof = probe_repair_profile(ok, "m")
    assert prof.multi_edit_atomic == 1.0
    assert "multi_edit_atomic" not in prof.routing()
