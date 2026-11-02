"""M9 / SA8 (S29-313f, M9-F + M9-Q): cheap generated probes +
the information-gain ranking — the eight generators around the
declared changed surface, the five named deterministic factors,
probes as DATA; never whole-project random testing.
"""

from __future__ import annotations

import json

import pytest

from capybase.semantic_probes import (
    FACTOR_WEIGHTS,
    KIND_LIVE_SURFACE,
    ChangedSurface,
    GeneratedInput,
    ParameterSpec,
    ProbeSpec,
    ProbeTemplate,
    generate_inputs,
    generate_probes,
    rank_probes,
)

TEMPLATE = ProbeTemplate(
    ("python", "-c", "from lib import {entity}; "
                     "print({entity}({input}))"))

SURFACE = ChangedSurface(
    entity="parse",
    primary_type="str",
    parameters=(ParameterSpec("payload", "str", ("doc.xml",)),),
    enum_members=("Strict", "Lenient"),
    constants=("v2", 42),
    test_literals=(GeneratedInput(
        "", "test_literal", "existing_test_literal",
        region="empty-input branch",
        detail="from test_parse_basic"),),
    branch_cases=(GeneratedInput(
        "edge.json", "branch_case", "branch_added_case",
        provenance="replay", region="empty-input branch",
        detail="R's new case"),),
    historical_inputs=(GeneratedInput(
        "case.bin", "historical", "historical_failure_input",
        provenance="target", detail="the 0119 witness"),),
    changed_regions=("empty-input branch", "error path"),
    covered_classes=("test_literal",),
)


def test_the_live_surface_kind():
    """M9/SA21's origin kind: the step's own conflicted file run
    as an import-time probe — honestly named, and NOT
    predicted-to-differ on its origin alone (the M9-T ladder's
    discipline: the origin is provenance, not prediction)."""
    from capybase.semantic_probes import _PREDICTED_TO_DIFFER
    assert KIND_LIVE_SURFACE == "live_surface"
    assert KIND_LIVE_SURFACE not in _PREDICTED_TO_DIFFER


def test_canonical_generation():
    """The eight generators in canonical order, the template
    substituted (entity + the JSON form of the value — the same
    value space SA6/SA7 live in), ids content-derived, and the
    dedup collapsing duplicates to the FIRST origin (the
    canonical fixture's own boundary:empty_string folds into
    the ''-test-literal)."""
    probes = generate_probes(SURFACE, TEMPLATE)
    classes = [p.input_class for p in probes]
    assert classes[:7] == [
        "test_literal",          # the existing test's ''
        "branch_case",           # R's own case
        "param:str",             # the parameter's example
        "enum_member", "enum_member",
        "constant", "constant",
    ]
    assert "boundary:empty_string" not in classes   # deduped
    assert "boundary:minimal_string" in classes
    assert classes[-4:] == ["historical", "none",
                            "type_constraint",
                            "type_constraint"]
    # the substitution
    first = probes[0]
    assert first.command == (
        "python", "-c",
        'from lib import parse; print(parse(""))')
    assert first.probe_id.startswith("pr-")
    assert first.focus == "parse"
    # determinism, ids included
    assert generate_probes(SURFACE, TEMPLATE) == probes
    # every command unique (the dedup invariant)
    cmds = [p.command for p in probes]
    assert len(cmds) == len(set(cmds))
    # the int constant substitutes unquoted, None as null
    assert any("parse(42)" in p.command[-1] for p in probes)
    assert any("parse(null)" in p.command[-1] for p in probes)


def test_dedup_keeps_first_origin():
    """The same value from two generators is ONE probe, carrying
    the FIRST generator's origin — duplicates are overlapping
    surface material, not an error."""
    surface = ChangedSurface(
        entity="parse", constants=("dup",),
        test_literals=(GeneratedInput(
            "dup", "test_literal", "existing_test_literal"),))
    probes = generate_probes(surface, TEMPLATE)
    dup = [p for p in probes if p.input_value == "dup"]
    assert len(dup) == 1
    assert dup[0].origin_kind == "existing_test_literal"


def test_ranking_factor_table():
    """Each factor fires exactly when it should: touches (the
    focus matches the surface's entity), provenance (the input
    came from a branch), region (a changed region), new class
    (not covered by the existing tests), predicted-to-differ
    (the boundary/type/historical kinds)."""
    probes = generate_probes(SURFACE, TEMPLATE)
    # key by probe_id — NEVER by id(): two generate_probes calls
    # produce distinct objects whose ids the first call's
    # garbage-collected temporaries may have reused (the trap
    # this battery itself fell into on its first run)
    ranked = {p.probe_id: r
              for p, r in rank_probes(probes, SURFACE)}
    by_class = {p.input_class: (p, ranked[p.probe_id])
                for p in probes}

    branch, r = by_class["branch_case"]
    assert r.factors == (
        "touches_changed_entity", "branch_provenance",
        "differing_control_flow_region", "new_input_class")
    assert r.score == sum(FACTOR_WEIGHTS[f]
                          for f in r.factors) == 30

    hist, r = by_class["historical"]
    assert "predicted_to_differ" in r.factors
    assert r.score == 27

    # the covered class does NOT count as new
    lit, r = by_class["test_literal"]
    assert "new_input_class" not in r.factors
    assert "differing_control_flow_region" in r.factors
    assert r.score == 20

    # boundaries: new + predicted, but no region knowledge
    b, r = by_class["boundary:minimal_string"]
    assert r.factors == ("touches_changed_entity",
                         "new_input_class",
                         "predicted_to_differ")

    # a probe for ANOTHER entity touches nothing here
    foreign = ProbeSpec(
        probe_id="pr-x", command=("python", "-c", "other"),
        cwd_rel="", focus="serialize", input_value=None,
        input_class="none", origin_kind="type_constraint",
        provenance="", region="", detail="")
    _, r = rank_probes([foreign], SURFACE)[0]
    assert r.factors == ("new_input_class", "predicted_to_differ")

    # a region NOT in changed_regions does not fire
    stranger = GeneratedInput("z", "stranger", "parameter",
                              region="unchanged region")
    surface2 = ChangedSurface(
        entity="e", changed_regions=("a",),
        covered_classes=tuple())
    (p2, r2), = rank_probes(
        [_build(stranger, surface2)], surface2)
    assert "differing_control_flow_region" not in r2.factors


def _build(item, surface):
    from capybase.semantic_probes import _build_spec
    return _build_spec(surface, TEMPLATE, item)


def test_ordering_stability():
    """Score descending; ties keep generation order — a pure
    ordering, byte-for-byte reproducible."""
    probes = generate_probes(SURFACE, TEMPLATE)
    ranked = rank_probes(probes, SURFACE)
    scores = [r.score for _, r in ranked]
    assert scores == sorted(scores, reverse=True)
    # the 19-score group (the ladder boundaries, the null input,
    # and the type confusions — all new-class and
    # predicted-to-differ) keeps generation order
    bounds = [p.input_class for p, r in ranked
              if r.score == 19]
    assert bounds == ["boundary:minimal_string",
                      "boundary:unicode_string",
                      "boundary:long_string", "none",
                      "type_constraint", "type_constraint"]
    assert rank_probes(probes, SURFACE) == ranked


def test_boundary_ladders():
    """The per-kind ladders; an unknown primary_type yields no
    boundary probes (recorded, not guessed)."""
    surface = ChangedSurface(entity="parse", primary_type="int")
    classes = [i.input_class for i in generate_inputs(surface)]
    assert "boundary:zero" in classes
    assert "boundary:int32_max" in classes
    assert "boundary:empty_string" not in classes

    surface_f = ChangedSurface(entity="parse", primary_type="float")
    assert "boundary:huge_float" in [
        i.input_class for i in generate_inputs(surface_f)]

    unknown = ChangedSurface(entity="parse", primary_type="bytes")
    classes_u = [i.input_class
                 for i in generate_inputs(unknown)]
    assert not any(c.startswith("boundary:")
                   for c in classes_u)
    assert classes_u == ["none"]    # the universal null input

    # the type constraints follow the primary type
    surface_l = ChangedSurface(entity="parse", primary_type="list")
    details = [i.detail for i in generate_inputs(surface_l)
               if i.origin_kind == "type_constraint"]
    assert any("dict for a list" in d or "{}" in d
               for d in details)


def test_provenance_gate():
    """A branch case without provenance is a mislabeled surface
    — the gate before use, loud."""
    with pytest.raises(ValueError, match="provenance"):
        generate_probes(ChangedSurface(
            entity="parse",
            branch_cases=(GeneratedInput(
                "x", "branch_case", "branch_added_case"),)),
            TEMPLATE)


def test_construction_and_store_gates():
    """The review's three doors: direct construction validates
    what from_dict validates (a set input_value never reaches
    the caller's json.dumps to explode there); a bad parameter
    example is rejected naming ITS parameter; and a truncated
    store dict is garbled, not defaulted — a missing
    input_value must not silently fabricate the null input
    under a borrowed class label."""
    with pytest.raises(ValueError, match="JSON value"):
        ProbeSpec(probe_id="pr-x",
                  command=("python", "-c", "x"), cwd_rel="",
                  focus="parse",
                  input_value={"a": {1, 2}},
                  input_class="constant",
                  origin_kind="constant", provenance="",
                  region="", detail="")
    with pytest.raises(ValueError, match="'payload'"):
        ParameterSpec("payload", "str", ({"bad": {1}},))

    full = {"probe_id": "pr-x",
            "command": ["python", "-c", "x"], "focus": "parse",
            "input_value": 1, "input_class": "constant",
            "origin_kind": "constant"}
    for missing in ("probe_id", "command", "focus",
                    "input_value", "input_class",
                    "origin_kind"):
        d = dict(full)
        del d[missing]
        with pytest.raises(ValueError,
                           match="required field"):
            ProbeSpec.from_dict(d)


def test_substitution_is_injection_safe():
    """A generated value containing the literal '{entity}' or
    '{input}' text cannot double-substitute: the entity replace
    runs BEFORE the value is inserted, and only the first
    {input} slot is ever rewritten."""
    template = ProbeTemplate(
        ("python", "-c", "print('{input}') or f({input})"))
    surface = ChangedSurface(entity="parse", test_literals=(
        GeneratedInput("use {entity} here {input}",
                       "test_literal",
                       "existing_test_literal"),))
    probe = generate_probes(surface, template)[0]
    assert probe.command[-1] == \
        'print(\'"use {entity} here {input}"\') or f({input})'


def test_strict_store():
    """The P73 pattern with the standing lesson: JSON roundtrip
    exact for every IR piece, and garbled entries rejected with
    the type named — no silent coercion."""
    probes = generate_probes(SURFACE, TEMPLATE)
    for p in probes:
        rt = ProbeSpec.from_dict(
            json.loads(json.dumps(p.to_dict())))
        assert rt == p
    rt_surface = ChangedSurface.from_dict(
        json.loads(json.dumps(SURFACE.to_dict())))
    assert rt_surface == SURFACE

    d = probes[0].to_dict()
    d["command"] = ["python", 7]
    with pytest.raises(ValueError, match="command"):
        ProbeSpec.from_dict(d)

    d = probes[0].to_dict()
    d["input_value"] = {("a",): 1}      # a tuple key is not JSON
    with pytest.raises(ValueError, match="JSON value"):
        ProbeSpec.from_dict(d)

    with pytest.raises(ValueError, match="GeneratedInput"):
        ChangedSurface(entity="parse",
                       test_literals=( GeneratedInput(
                           "x", "c", "k"), "not-an-input"))
    with pytest.raises(ValueError, match="ParameterSpec"):
        ChangedSurface(entity="parse",
                       parameters=(("payload", "str"),))
    with pytest.raises(ValueError, match="string"):
        ChangedSurface(entity="parse",
                       enum_members=("Strict", 7))


def test_the_language_checkers_table():
    """S29-377 (S29-376's recorded increment): the step probe's
    selection is LANGUAGE-AWARE — python unchanged (the file
    as an import-time script), c/cpp via cc/c++
    -fsyntax-only (parse-level acceptance; out-of-tree
    includes fail identically on all four versions — uniform
    errors stay honest AGREEDs), php -l capability-gated,
    rust recorded-out (single-file rustc is uniform-error
    noise — the harness's own finding)."""
    from capybase.semantic_probes import select_step_probe
    # python unchanged
    (probe, reason) = select_step_probe({"f.py": 1})
    assert probe[0] == "f.py" and probe[2] == "file_import"
    assert probe[1][1:] == ("f.py",) and reason == ""
    # c/cpp/php parse checkers, sorted-first precedence
    (probe, _) = select_step_probe({"z.py": 1, "a.c": 1})
    assert probe == ("a.c", ("cc", "-fsyntax-only", "a.c"),
                     "file_parse")
    (probe, _) = select_step_probe({"m.hpp": 1, "b.cpp": 1})
    assert probe[0] == "b.cpp" and probe[1] == (
        "c++", "-fsyntax-only", "b.cpp")
    (probe, reason) = select_step_probe({"x.php": 1})
    # php is capability-gated: the argv where php exists, the
    # NAMED decline where it does not (this box: absent)
    assert (probe is not None
            and probe[1] == ("php", "-l", "x.php")) or \
           (probe is None and "php not available" in reason)
    # rust declines by name (recorded-out)
    (probe, reason) = select_step_probe({"f.rs": 1})
    assert probe is None and "rust" in reason
    # no covered surface at all
    (probe, reason) = select_step_probe({"Cargo.toml": 1})
    assert probe is None and "no probe surface" in reason


def test_the_capability_decline_is_named(monkeypatch):
    """An absent checker binary is a NAMED decline — never a
    garbage rc-127 probe on all four versions."""
    import capybase.semantic_probes as sp
    (probe, reason) = sp.select_step_probe({"f.c": 1})
    if probe is not None:  # cc exists here; force the leg
        monkeypatch.setattr(sp._shutil, "which",
                            lambda b: None)
        (probe, reason) = sp.select_step_probe({"f.c": 1})
    # RR16-03: the decline now names the EXHAUSTION (candidates
    # were iterated; none's checker was available) rather than
    # the first candidate's binary — the message changed, the
    # named-decline contract did not
    assert probe is None and "no candidate's checker" in reason


def test_rr16_03_missing_checker_falls_through_to_next_candidate():
    """RR16-03: the old selection checked ONLY sorted(covered)[0]'s
    binary — an alphabetically-earlier file whose interpreter was
    missing (php) starved a perfectly probe-able .py sibling (probe
    pre-fix with which() monkeypatched: (None, 'php not available for
    api/client.php')). Candidates are iterated until an available
    checker is found; only genuine exhaustion declines."""
    from unittest import mock
    import capybase.semantic_probes as sp

    with mock.patch.object(
            sp._shutil, "which",
            lambda b: None if b == "php" else f"/usr/bin/{b}"):
        probe, reason = sp.select_step_probe(
            {"api/client.php": 1, "scripts/worker.py": 1})
        assert probe == ("scripts/worker.py",
                         (sp._sys.executable, "scripts/worker.py"),
                         "file_import")
        assert reason == ""
        # every candidate's checker missing -> the named exhaustion
        probe2, reason2 = sp.select_step_probe({"only.php": 1})
        assert probe2 is None and "no candidate's checker" in reason2
    # with everything present, the sorted-first candidate still wins
    probe3, _ = sp.select_step_probe({"a.php": 1, "b.py": 1})
    assert probe3[0] == "a.php"


def test_rr25_23_nan_richer_dedup_and_suffix():
    """RR25-23 (probe verbatim: GeneratedInput accepted
    float('nan') — json.dumps defaults allow_nan and the value
    serialized as a bare NaN token into the probe command; a
    branch case testing the SAME value as a plain test literal
    was dropped by first-wins dedup, stripping provenance/region/
    new-class factors — the probe demoted from score 30 to 16,
    dead last, and truncated out of a tight top-k; foo.CPP was
    declined 'no probe surface'; and an entity containing
    '{input}' substituted the value into the entity's own text).
    NaN/Infinity refuse at intake, the RICHER item wins the
    command collision, the substitution is one simultaneous pass,
    and suffixes normalize lowercase."""
    import pytest

    from capybase.semantic_probes import (
        ChangedSurface, GeneratedInput, KIND_BRANCH_CASE,
        KIND_TEST_LITERAL, ProbeTemplate, _build_spec,
        generate_probes, rank_probes, select_step_probe)

    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError, match="JSON value"):
            GeneratedInput(value=bad, input_class="c",
                           origin_kind=KIND_TEST_LITERAL)

    surf = ChangedSurface(
        entity="fn",
        test_literals=(GeneratedInput(
            value="same", input_class="lit",
            origin_kind=KIND_TEST_LITERAL),),
        branch_cases=(GeneratedInput(
            value="same", input_class="br",
            origin_kind=KIND_BRANCH_CASE,
            provenance="replay", region="r1"),),
        changed_regions=("r1",), covered_classes=("lit",))
    probes = generate_probes(
        surf, ProbeTemplate(command=("run", "{entity}", "{input}")))
    top_probe, top_rank = rank_probes(probes, surf)[0]
    assert top_probe.origin_kind == KIND_BRANCH_CASE
    assert top_probe.provenance == "replay"
    assert top_rank.score == 30
    assert "branch_provenance" in top_rank.factors
    assert "new_input_class" in top_rank.factors
    # one command per value (the collision collapsed, not doubled)
    cmds = [p.command for p in probes]
    assert len(cmds) == len(set(cmds))

    # uppercase extensions normalize
    got, why = select_step_probe({"a.PY": []})
    assert got is not None and got[0] == "a.PY", why
    # an entity containing the other placeholder: the entity's
    # text stays literal, the template's {input} takes the value
    s2 = ChangedSurface(
        entity="fn{input}",
        test_literals=(GeneratedInput(
            value="v", input_class="lit",
            origin_kind=KIND_TEST_LITERAL),))
    spec = _build_spec(
        s2, ProbeTemplate(command=("run", "{entity}", "{input}")),
        s2.test_literals[0])
    assert spec.command == ("run", "fn{input}", '"v"')
