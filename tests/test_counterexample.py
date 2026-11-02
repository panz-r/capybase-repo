"""M9 / SA6 (S29-313f, M9-I): the Counterexample IR — the
universal artifact; the authority discipline (no violated
expectation, no counterexample); the store roundtrip; the
to-Diagnostic adapter riding the causal machinery unchanged.
"""

from __future__ import annotations

import json

import pytest

import capybase.semantic_assurance as sa
from capybase.causal_validation import ROLE_ROOT, Diagnostic, build_families
from capybase.counterexample import (
    Counterexample,
    counterexample_from,
    counterexample_id_for,
    probe_ref_from,
)
from capybase.semantic_assurance import (
    BehaviorClass,
    BehaviorObservation,
    BehaviorVector,
    BehaviorVersion,
    ResultKind,
    behavioral_obligation_from,
    classify_behavior,
)

CMD = ["python", "-c", "from lib import parse; print(parse(''))"]


def _obs(version, normalized, *, probe_id="p-o17", in_f=None,
         env_f="envf123", kind=ResultKind.OUTPUT):
    return BehaviorObservation(
        probe_id=probe_id, version=version,
        input_fingerprint=in_f if in_f is not None
        else sa._input_fingerprint(CMD, ""),
        result_kind=kind, normalized_observation=normalized,
        raw_observation=BehaviorVector(exit_code=0, stdout=normalized),
        environment_fingerprint=env_f)


def _srtc():
    """The O17 shape: S/T raise ValueError, the replay changed it
    to None, the candidate FAILED to preserve the replay's
    behavior (it still raises)."""
    s = _obs(BehaviorVersion.SOURCE, "ValueError")
    r = _obs(BehaviorVersion.REPLAY, "None")
    t = _obs(BehaviorVersion.TARGET, "ValueError")
    c = _obs(BehaviorVersion.CANDIDATE, "ValueError")
    probe = probe_ref_from(CMD, (s, r, t, c))
    cls = classify_behavior(s, r, t, c)
    obl = behavioral_obligation_from(cls,
                                     source_obligations=("po-42",))
    return probe, cls, obl


def test_canonical_o17_end_to_end():
    """The registration's own story as one artifact: the four
    behaviors, the violated obligations (the SA3 id first, the
    structural ids it extends after), the involved entities, the
    class, the relation, the reproducer, and the authority-naming
    evidence line — never a numeric confidence."""
    probe, cls, obl = _srtc()
    cx = counterexample_from(cls, obl, probe=probe,
                             involved_entities=("parse",))
    assert cx.classification is BehaviorClass.REPLAY_ONLY
    assert cx.expected_relation == "candidate == replay"
    assert cx.violated_obligations == ("bo-p-o17", "po-42")
    assert cx.involved_entities == ("parse",)
    assert cx.source_behavior.normalized == "ValueError"
    assert cx.replay_behavior.normalized == "None"
    assert cx.target_behavior.normalized == "ValueError"
    assert cx.candidate_behavior.normalized == "ValueError"
    assert cx.candidate_behavior.result_kind == "output"
    # the pre-SA7 reproducer IS the probe's own command
    assert cx.minimal_input == {"command": list(CMD), "cwd_rel": ""}
    assert any("authority=direct_behavioral_witness" in e
               and "probe=p-o17" in e
               and "input_fingerprint=" in e
               for e in cx.evidence)
    # the id is content-derived: deterministic and
    # divergence-sensitive
    again = counterexample_from(cls, obl, probe=probe,
                                involved_entities=("parse",))
    assert again.counterexample_id == cx.counterexample_id
    other = _obs(BehaviorVersion.CANDIDATE, "a third behavior")
    cls2 = classify_behavior(_obs(BehaviorVersion.SOURCE, "ValueError"),
                             _obs(BehaviorVersion.REPLAY, "None"),
                             _obs(BehaviorVersion.TARGET, "ValueError"),
                             other)
    cx2 = counterexample_from(cls2, behavioral_obligation_from(cls2),
                              probe=probe)
    assert cx2.counterexample_id != cx.counterexample_id
    # an explicit minimal_input overrides (SA7's seam)
    cx3 = counterexample_from(cls, obl, probe=probe,
                              minimal_input={"argv": ["--timeout", "0"]})
    assert cx3.minimal_input == {"argv": ["--timeout", "0"]}


def test_authority_discipline():
    """No violated expectation, no counterexample — the same gate
    SA3 enforces: satisfied, UNKNOWN, and the interaction class
    all yield None (the interaction's witness is a semantic
    residual for the resolver, not a repair driver)."""
    probe, cls, obl = _srtc()
    s = _obs(BehaviorVersion.SOURCE, "ValueError")
    r = _obs(BehaviorVersion.REPLAY, "None")
    t = _obs(BehaviorVersion.TARGET, "ValueError")

    # satisfied: the candidate preserved the replay's behavior
    ok = classify_behavior(s, r, t, _obs(BehaviorVersion.CANDIDATE,
                                         "None"))
    assert ok.candidate_preserved is True
    assert behavioral_obligation_from(ok) is None
    assert counterexample_from(ok, None, probe=probe) is None

    # UNKNOWN poisons: no observation, no authority
    def unk(version):
        return BehaviorObservation(
            probe_id="p-o17", version=version,
            input_fingerprint=sa._input_fingerprint(CMD, ""),
            result_kind=ResultKind.UNKNOWN,
            normalized_observation="unknown",
            raw_observation=BehaviorVector(exit_code=-2),
            environment_fingerprint="envf123")
    unknown = classify_behavior(*(unk(v) for v in BehaviorVersion))
    assert unknown.classification is BehaviorClass.UNKNOWN
    assert counterexample_from(
        unknown, behavioral_obligation_from(unknown),
        probe=probe) is None

    # interaction: all three differ — witness only, nothing owed
    inter = classify_behavior(
        _obs(BehaviorVersion.SOURCE, "a"),
        _obs(BehaviorVersion.REPLAY, "b"),
        _obs(BehaviorVersion.TARGET, "c"),
        _obs(BehaviorVersion.CANDIDATE, "x"))
    assert inter.classification is BehaviorClass.INTERACTION
    assert inter.semantic_residual is True
    assert counterexample_from(
        inter, behavioral_obligation_from(inter), probe=probe) is None


def test_pair_laundering_raises():
    """A classification/obligation pair that does not belong to
    the SAME violation is a laundering attempt: probe/class
    mismatch raises, and so does the subtler witness mismatch —
    two classifications of different candidate observations can
    share probe_id and class (the live probe's find)."""
    probe, cls1, obl1 = _srtc()
    s = _obs(BehaviorVersion.SOURCE, "ValueError")
    r = _obs(BehaviorVersion.REPLAY, "None")
    t = _obs(BehaviorVersion.TARGET, "ValueError")

    other_probe = classify_behavior(
        *[_obs(v, "z", probe_id="p-other")
          for v in BehaviorVersion])
    with pytest.raises(ValueError, match="do not belong"):
        counterexample_from(other_probe, obl1, probe=probe)

    cls2 = classify_behavior(s, r, t,
                             _obs(BehaviorVersion.CANDIDATE,
                                  "a third behavior"))
    obl2 = behavioral_obligation_from(cls2)
    with pytest.raises(ValueError, match="do not match"):
        counterexample_from(cls1, obl2, probe=probe)

    # the correct pair still builds
    cx = counterexample_from(cls1, obl1, probe=probe)
    assert cx.classification is BehaviorClass.REPLAY_ONLY


def test_store_roundtrip_strict():
    """The P73 store pattern with the SA5 lesson applied: JSON
    roundtrip exact, and a garbled entry REJECTED with its type
    named — no silent coercion anywhere."""
    probe, cls, obl = _srtc()
    cx = counterexample_from(cls, obl, probe=probe,
                             involved_entities=("parse",))
    rt = Counterexample.from_dict(json.loads(json.dumps(cx.to_dict())))
    assert rt == cx

    base = cx.to_dict()
    base["minimal_input"] = ["not", "a", "dict"]
    with pytest.raises(ValueError, match="minimal_input"):
        Counterexample.from_dict(base)

    base = cx.to_dict()
    base["classification"] = "mostly_fine"
    with pytest.raises(ValueError, match="not a BehaviorClass"):
        Counterexample.from_dict(base)

    base = cx.to_dict()
    base["evidence"] = ["ok", 0.91]
    with pytest.raises(ValueError, match="must be a string"):
        Counterexample.from_dict(base)

    base = cx.to_dict()
    base["probe"] = {"probe_id": "p", "command": ["python", 7]}
    with pytest.raises(ValueError, match="command"):
        Counterexample.from_dict(base)


def test_no_silent_coercion():
    """The review's finds, pinned: a bare string never iterates
    per character into entities/evidence, minimal_input never
    coerces a pair list, the probe-id override never renames the
    run, and the STORE never resurrects what the factory refuses
    to build (UNKNOWN has no authority, INTERACTION is a
    residual, and zero violated obligations contradicts the
    authority discipline)."""
    probe, cls, obl = _srtc()
    for kw in ({"involved_entities": "parse"},
               {"evidence": "one line"},
               {"minimal_input": [("a", 1)]}):
        with pytest.raises(ValueError):
            counterexample_from(cls, obl, probe=probe, **kw)

    with pytest.raises(ValueError, match="disagrees"):
        probe_ref_from(CMD, [_obs(v, "x") for v in BehaviorVersion],
                       probe_id="p-someone-else")
    # an override that AGREES with the observations is a no-op
    assert probe_ref_from(
        CMD, [_obs(v, "x") for v in BehaviorVersion],
        probe_id="p-o17").probe_id == "p-o17"

    for bad_cls in ("unknown", "interaction"):
        d = {"counterexample_id": "cx-f", "probe": {"probe_id": "p"},
             "classification": bad_cls}
        with pytest.raises(ValueError,
                           match="cannot carry classification"):
            Counterexample.from_dict(d)

    d = {"counterexample_id": "cx-f", "probe": {"probe_id": "p"},
         "classification": "replay_only", "violated_obligations": []}
    with pytest.raises(ValueError, match="zero violated obligations"):
        Counterexample.from_dict(d)


def test_diagnostic_adapter_rides_the_machinery():
    """to_diagnostic projects the counterexample onto the causal
    IR so attribution -> family -> cluster consumes it UNCHANGED:
    one root family per counterexample, honest tool name, the
    class riding in failure_class, and ordinary co-grouping with
    compiler diagnostics (two roots, two families)."""
    probe, cls, obl = _srtc()
    cx = counterexample_from(cls, obl, probe=probe,
                             involved_entities=("parse",))
    diag = cx.to_diagnostic()
    assert diag.tool == "semantic-probe"
    assert diag.role == ROLE_ROOT
    assert diag.severity == "error"
    assert diag.failure_class == "behavior_divergence:replay_only"
    assert diag.symbol == "parse"
    assert "candidate == replay" in diag.message
    assert "parse" in diag.message

    fams = build_families([diag])
    assert len(fams) == 1 and fams[0].root is diag
    assert "semantic-probe" in fams[0].family_id

    rustc = Diagnostic(tool="rustc", message="E0432 unresolved import",
                       code="E0432", symbol="oldapi",
                       failure_class="missing_symbol", role=ROLE_ROOT)
    fams = build_families([rustc, diag])
    assert len(fams) == 2
    assert {f.root.tool for f in fams} == {"rustc", "semantic-probe"}

    # no entities named: the symbol falls back to the probe id
    cx2 = counterexample_from(cls, obl, probe=probe)
    assert cx2.to_diagnostic().symbol == "p-o17"


def test_probe_ref_validation():
    """The reproducer must BE the run: identity disagreement and
    a command that does not hash to the observations' input
    fingerprint both raise (the CEGIS re-run would otherwise
    silently test something else)."""
    probe, cls, obl = _srtc()
    assert probe.probe_id == "p-o17"
    assert probe.command == tuple(CMD)

    mixed = [_obs(BehaviorVersion.SOURCE, "a"),
             _obs(BehaviorVersion.REPLAY, "b", probe_id="p-other")]
    with pytest.raises(ValueError, match="ONE probe run"):
        probe_ref_from(CMD, mixed)

    with pytest.raises(ValueError, match="reproducer"):
        probe_ref_from(["python", "-c", "something_else"],
                       [_obs(v, "x") for v in BehaviorVersion])

    # the probe id comes FROM the observations (the run is the
    # authority on its own name); the fingerprints too
    named = probe_ref_from(CMD, [_obs(v, "x") for v in BehaviorVersion])
    assert named.probe_id == "p-o17"
    assert named.input_fingerprint == sa._input_fingerprint(CMD, "")
    assert counterexample_id_for(named, BehaviorClass.REPLAY_ONLY,
                                 "None", "ValueError",
                                 ("bo-x",)).startswith("cx-")


def test_rr20_71_question_mark_key_is_the_two_sided_join_contract():
    """RR20-71 DISPOSITIONED (witness freeze; no source change): the
    adapter's diagnostic key deliberately leaves diag.path None —
    entities are BARE SYMBOLS at the only producer (differ.py:
    involved_entities=(spec.focus,) where focus is surface.entity,
    e.g. 'parse' — never 'src/auth.py::verify_token'), so the report's
    split('::')[0] path extraction would stuff a symbol into
    Diagnostic.path, violating the type's documented contract (the
    NORMALIZED repo-relative path) and mis-keying unclassified
    families (causal_validation keys them by path). The '?' leg is
    computed IDENTICALLY on both sides of the join (diagnostic_key
    here, repair_graph.build_repair_graph's own D{i}:... convention),
    and the D{index} + symbol legs disambiguate — cross-file
    counterexamples never collapse into one bucket (live-probed).
    File association rides to_cluster(files=...), not diag.path."""
    from capybase.counterexample import counterexample_from, ProbeRef
    probe, cls, obl = _srtc()
    cx_a = counterexample_from(cls, obl, probe=probe,
                               involved_entities=("verify_token",))
    probe_b = ProbeRef(command=("pytest", "pkg/net/x"), probe_id="p2",
                       cwd_rel="pkg/net")
    cx_b = counterexample_from(cls, obl, probe=probe_b,
                               involved_entities=("dial",))
    d1, d2 = cx_a.to_diagnostic(), cx_b.to_diagnostic()
    assert d1.path is None and d2.path is None
    k1, k2 = cx_a.diagnostic_key(0), cx_b.diagnostic_key(1)
    assert k1 == "D0:?:verify_token"
    assert k2 == "D1:?:dial"
    assert k1 != k2                      # never one bucket
    # the graph side computes the same keys from the projections
    graph_side = [f"D{i}:{(d.path or '?')}:{(d.symbol or '')[:40]}"
                  for i, d in enumerate((d1, d2))]
    assert graph_side == [k1, k2]


def test_rr26_05_symbol_fallback_cwd_hash_list_triples():
    """RR26-05 (probe verbatim: involved_entities=('',) stuffed an
    empty symbol and the diagnostic key read 'D0:?:' — an
    unmatchable key; and identical test subcommands in pkg/a and
    pkg/b produced COLLIDING counterexample ids — one package's
    failure masked the other's in the dedup cache). The symbol
    falls back to the first NON-EMPTY entity (then the probe id),
    cwd_rel rides the identity hash, and list triples are the
    same triples. LEG A's path=population REJECTED under the
    RR20-71 freeze: file association rides to_cluster(files=...),
    entities are bare symbols, and cwd_rel is a DIRECTORY — not
    the regressed file Diagnostic.path's contract names."""
    from capybase.counterexample import (
        BehaviorClass, Counterexample, ProbeRef,
        counterexample_id_for)

    probe = ProbeRef(probe_id="p1", command=("pytest",),
                     input_fingerprint="fp1", cwd_rel="tests/sub")
    cx = Counterexample(
        counterexample_id="cx-x", probe=probe,
        classification=BehaviorClass.REPLAY_ONLY,
        involved_entities=("",), violated_obligations=())
    assert cx.diagnostic_key(0) == "D0:?:p1"   # not "D0:?:"
    # a real entity still wins; the RR20-71 '?' contract holds
    cx2 = Counterexample(
        counterexample_id="cx-y", probe=probe,
        classification=BehaviorClass.REPLAY_ONLY,
        involved_entities=("verify_token",),
        violated_obligations=())
    assert cx2.diagnostic_key(0) == "D0:?:verify_token"

    # cross-directory ids distinct; same-directory ids stable
    pa = ProbeRef(probe_id="p1", command=("pytest",),
                  input_fingerprint="fp1", cwd_rel="pkg/a")
    pb = ProbeRef(probe_id="p1", command=("pytest",),
                  input_fingerprint="fp1", cwd_rel="pkg/b")
    ida = counterexample_id_for(pa, BehaviorClass.REPLAY_ONLY,
                                "exp", "act", ())
    idb = counterexample_id_for(pb, BehaviorClass.REPLAY_ONLY,
                                "exp", "act", ())
    assert ida != idb
    assert ida == counterexample_id_for(
        pa, BehaviorClass.REPLAY_ONLY, "exp", "act", ())

    # list triples are the same triples (JSON round-trips hand
    # callers lists)
    cluster = cx2.to_cluster(index=0,
                             files=[["f.py", "why", "snip"]])
    assert cluster.files[0].path == "f.py"
    import pytest as _pytest
    with _pytest.raises(ValueError, match="triples"):
        cx2.to_cluster(index=0, files=[["f.py", "why"]])
