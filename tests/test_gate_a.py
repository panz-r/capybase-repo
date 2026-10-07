"""Gate A (S29-253, continuous): the synthetic/property battery over
the M6 machinery. Most properties are pinned where their machinery
lives (the map below asserts every one has a home); two are THIS
file's own: commutativity on proven-disjoint footprints, and the
mutation-stability of inferred transformations."""

from __future__ import annotations

import re
from pathlib import Path

from capybase.cluster_repair import (
    RepairApplication,
    build_repair_plan,
    verify_plan,
)
from capybase.families import (
    TransformationFamily,
    apply_pattern,
    pattern_from_family,
)

# ---------------------------------------------------------------------------
# The property map — every Gate A property names its pinned home. A
# property without a home (or a home that stops existing) fails here.
# ---------------------------------------------------------------------------

PROPERTY_HOMES = {
    "plan_application_rollback":
        ("tests/test_causal_repair_loop.py",
         "test_p58_rollback_property_random_states"),
    "operation_ordering":
        ("tests/test_cluster_repair.py",
         "test_verify_rejects_multiple_ops_per_file"),
    "span_overlap":
        ("tests/test_cluster_repair.py",
         "test_verify_rejects_multiple_ops_per_file"),
    "preimage_mismatch":
        ("tests/test_repair_task.py",
         "test_replace_region_missing_preimage_declines"),
    "path_canonicalization":
        ("tests/test_tiers.py",
         "test_lazy_build_stashes_tier2_and_ensures_on_demand"),
    "root_grouping":
        ("tests/test_coalesce.py",
         "test_one_break_n_callers_coalesce_into_one_problem"),
    "anti_unification":
        ("tests/test_families.py",
         "test_pattern_generalizes_the_p61_gap"),
    "obligation_preservation":
        ("tests/test_adversarial.py",
         "test_laundering_declined_per_operation"),
    "cegis_lineage":
        ("tests/test_causal_repair_loop.py",
         "test_p66_frontier_downstream_reveal_earns_the_round"),
    "candidate_novelty":
        ("tests/test_causal_repair_loop.py",
         "test_loop_state_verdicts"),
    "transaction_rollback":
        ("tests/test_causal_repair_loop.py",
         "test_p54_snapshot_restore_round_trip"),
    "multi_operation_atomicity":
        ("tests/test_model_ladder.py",
         "test_multi_op_one_bad_operation_declines_all"),
    "commutativity_disjoint":
        ("tests/test_gate_a.py",
         "test_commutativity_on_proven_disjoint_footprints"),
    "mutation_stability":
        ("tests/test_gate_a.py",
         "test_inferred_transformations_survive_context_mutation"),
}


def _ops_for(texts):
    """Three heterogeneous operations on DISTINCT files: a typed
    rename, a family exact-shape rewrite, and a deletion-seam."""
    return [
        RepairApplication(
            file="caller.py",
            new_text=texts["caller.py"].replace("old()", "new()"),
            mechanism="typed_UPDATE_CALL",
            evidence=("e",), changed_lines=(1,),
            rewrites=(("old()", "new()"),)),
        RepairApplication(
            file="helper.py",
            new_text=texts["helper.py"].replace("mode = 1",
                                                "mode = 2"),
            mechanism="family_member_substitution",
            evidence=("e",), changed_lines=(2,),
            rewrites=(("mode = 1", "mode = 2"),)),
        RepairApplication(
            file="extra.py",
            new_text="keep()\n",
            mechanism="family_argument_deletion",
            evidence=("e",), changed_lines=(1,),
            rewrites=(("stale(1)", "keep()"),)),
    ]


def _apply_all(ops, texts):
    out = dict(texts)
    for op in ops:                    # each op carries its FULL file
        out[op.file] = op.new_text
    return out


def test_commutativity_on_proven_disjoint_footprints():
    """Gate A's commutativity property: when the verifier proves the
    footprint disjoint (one operation per file), A∘B == B∘A — every
    permutation of the plan's operations produces the IDENTICAL
    resulting texts, and the verifier's verdict is permutation-
    invariant."""
    import itertools

    texts = {"caller.py": "old()\n",
             "helper.py": "x = 0\nmode = 1\n",
             "extra.py": "stale(1)\n"}
    ops = _ops_for(texts)
    plan = build_repair_plan(ops, origin="deterministic",
                             scope=tuple(sorted(texts)),
                             expected_effect="e")
    assert plan is not None
    assert verify_plan(plan, texts, [], repo=".") == []

    results = set()
    verdicts = set()
    for perm in itertools.permutations(ops):
        permuted = _apply_all(perm, texts)
        results.add(tuple(sorted(permuted.items())))
        p = build_repair_plan(list(perm), origin="deterministic",
                              scope=tuple(sorted(texts)),
                              expected_effect="e")
        verdicts.add(tuple(verify_plan(p, texts, [], repo=".")))
    assert len(results) == 1, "disjoint ops must commute"
    assert verdicts == {()}, "the verdict is permutation-invariant"
    # and the result carries every operation's effect
    final = _apply_all(ops, texts)
    assert final["caller.py"] == "new()\n"
    assert final["helper.py"] == "x = 0\nmode = 2\n"
    assert final["extra.py"] == "keep()\n"


def test_commutativity_breaks_are_caught_not_hidden():
    """The same-file shape does NOT commute (each op carries the full
    file — last wins), which is exactly why the verifier REJECTS it:
    the commutativity property is enforced by rejection, never
    assumed silently."""
    texts = {"a.py": "x = 1\ny = 2\n"}
    op1 = RepairApplication(
        file="a.py", new_text="X = 1\ny = 2\n", mechanism="m1",
        evidence=("e",), changed_lines=(1,), rewrites=(("x", "X"),))
    op2 = RepairApplication(
        file="a.py", new_text="x = 1\nY = 2\n", mechanism="m2",
        evidence=("e",), changed_lines=(2,), rewrites=(("y", "Y"),))
    plan = build_repair_plan([op1, op2], origin="deterministic",
                             scope=("a.py",), expected_effect="e")
    assert plan is not None
    reasons = verify_plan(plan, texts, [])
    assert any("multiple operations" in r for r in reasons)


# ---------------------------------------------------------------------------
# The mutation-stability property: inferred transformations (the P62
# patterns) keep their matching SEMANTICS under variable-name,
# whitespace, and unrelated-context mutation.
# ---------------------------------------------------------------------------

def _pattern():
    fam = TransformationFamily(
        kind="ARGUMENT_ADDITION", old="connect(host)",
        new="connect(host, 5432)", symbol="connect",
        evidence=(), exemplars=(("connect(host)",
                                 "connect(host, 5432)"),),
        source_files=("lib.py",), sightings=2)
    return pattern_from_family(fam)


def test_inferred_transformations_survive_context_mutation():
    """Mutating variable names, whitespace, and unrelated context
    leaves the pattern's MATCHING SEMANTICS stable: exactly the
    transformation sites match, each with its own argument."""
    pat = _pattern()
    assert pat is not None
    cases = {
        # the argument renamed — still one site, its own value
        "out = connect(some_other_name)\n":
            "out = connect(some_other_name, 5432)\n",
        # unrelated context around — no false matches
        "a = 1\nb = 2\nout = connect(cfg_host)\nc = 3\n":
            "a = 1\nb = 2\nout = connect(cfg_host, 5432)\nc = 3\n",
        # interior whitespace: the padded argument is CAPTURED, and
        # the substitution keeps it VERBATIM — the transformation
        # adds exactly the pattern's tokens, never normalizes the
        # site's own spacing (stability = no drift either way)
        "out = connect( host )\n":
            "out = connect( host , 5432)\n",
        # an identifier-suffix callee — the boundary guard holds
        "out = xconnect(host)\n": None,
        # two sites — both transform
        "p = connect(a)\nq = connect(b)\n":
            "p = connect(a, 5432)\nq = connect(b, 5432)\n",
    }
    for text, expected in cases.items():
        got, _lines, _pairs, why = apply_pattern(text, pat)
        assert got == expected, (text, got, why)


def test_pattern_variables_rename_without_semantic_drift():
    """Member-shape patterns under RECEIVER mutation: any receiver
    transforms identically (the variable is the receiver, the
    semantics stable); a DIFFERENT callee never matches."""
    fam = TransformationFamily(
        kind="MEMBER_SUBSTITUTION", old="m.old(x)", new="m.new(x)",
        symbol="old", evidence=(),
        exemplars=(("m.old(x)", "m.new(x)"),),
        source_files=(), sightings=2)
    pat = pattern_from_family(fam)
    assert pat.old == "$recv.old($a1)"
    for recv in ("obj", "self.cfg", "items[0]"):
        text = f"v = {recv}.old(k)\n"
        got, _c, _p, _w = apply_pattern(text, pat)
        assert got == f"v = {recv}.new(k)\n", recv
    # the boundary guard: a different callee never matches
    got2, _c2, _p2, _w2 = apply_pattern("v = obj.other(k)\n", pat)
    assert got2 is None


def test_every_gate_a_property_has_a_pinned_home():
    """The map is the gate's coverage ledger: each property names a
    file (and where applicable a test) that EXISTS — a renamed or
    deleted home fails here, keeping the list honest."""
    root = Path(__file__).parent.parent
    for prop, (fname, test_name) in PROPERTY_HOMES.items():
        path = root / fname
        assert path.exists(), f"{prop}: home file {fname} missing"
        if test_name is not None:
            content = path.read_text()
            assert f"def {test_name}(" in content, \
                f"{prop}: home test {test_name} missing in {fname}"


def test_hand_built_repeated_variable_pattern_declines():
    """The S29-301 review's find: a pattern repeating a variable
    cannot compile (duplicate group names) — apply_pattern declines
    honestly instead of raising re.error out of the repair path."""
    from capybase.families import TransformationPattern
    bad = TransformationPattern(
        kind="ARGUMENT_ADDITION", old="f($a1) + g($a1)",
        new="f($a1, 0) + g($a1)", symbol="f", variables=("$a1",),
        source="hand", family_old="f(x) + g(x)",
        family_new="f(x, 0) + g(x)")
    got, _c, _p, why = apply_pattern("f(1) + g(1)", bad)
    assert got is None
    assert "cannot compile" in why
