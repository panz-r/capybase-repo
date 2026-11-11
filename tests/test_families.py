"""P61 (S29-253's M6-B): the transformation FAMILIES — the twelve
kinds, the pure classifier, the miner (conflicts decline), the
EVIDENCE LAW gate (never lexical similarity alone; the suggestion
alone stays insufficient), the exact-text applier, and the M4
integration after M1/M2+M3 decline."""

from __future__ import annotations

from capybase.causal_validation import Diagnostic
from capybase.cluster_repair import attempt_cluster_repairs
from capybase.families import (
    ARGUMENT_ADDITION,
    ARGUMENT_DELETION,
    ARGUMENT_REORDERING,
    CALL_RENAME,
    DECLARATION_SYNC,
    DEFAULT_ARG_INTRODUCTION,
    FAMILY_KINDS,
    FIELD_TO_ACCESSOR,
    IMPORT_UPDATE,
    MEMBER_SUBSTITUTION,
    OWNERSHIP_MOVE,
    SIGNATURE_PROPAGATION,
    WRAPPER,
    TransformationFamily,
    apply_family,
    classify_transformation,
    family_gate,
    mine_families,
)
from capybase.repair_graph import (
    CandidateEdit,
    build_repair_graph,
    extract_repair_cluster,
)


def _edit(id_, file, before, after, span=(1, 1)):
    return CandidateEdit(id=id_, file=file, span=span, before=before,
                         after=after, provenance="resolver")


def _graph(texts, targets, edits, diags):
    return build_repair_graph(candidate_texts=texts,
                              target_texts=targets, edits=edits,
                              new_diagnostics=diags)


# --- the classifier ---------------------------------------------------------

def test_classifier_covers_the_twelve_kinds():
    pairs = [
        ("m.old(x)", "m.new(x)", MEMBER_SUBSTITUTION),
        ("old(x)", "new(x)", CALL_RENAME),
        ("f(x)", "f(x, cfg)", ARGUMENT_ADDITION),
        ("f(x, y)", "f(x)", ARGUMENT_DELETION),
        ("f(a, b)", "f(b, a)", ARGUMENT_REORDERING),
        ("f(x)", "f(x, 0)", DEFAULT_ARG_INTRODUCTION),
        ("f(x)", "g(f(x))", WRAPPER),
        ("def f(a):", "def f(a, b):", DECLARATION_SYNC),
        ("m.fld", "m.get_fld()", FIELD_TO_ACCESSOR),
        ('#include "a.h"', '#include "b.h"', IMPORT_UPDATE),
        ("a.f(x)", "b.f(x)", OWNERSHIP_MOVE),
    ]
    for before, after, kind in pairs:
        assert classify_transformation(before, after) == kind, \
            (before, after)


def test_classifier_never_accepts_lexical_noise():
    """The vocabulary covers shapes, not similarity: unlike texts,
    whole-line rewrites, and field renames are NOT transformations."""
    for before, after in (("alpha beta", "gamma delta"),
                          ("m.fld", "m.other"),
                          ("same line", "same line"),
                          ("return os.path.join(a, b)",
                           "path = os.path.join(a, b)")):
        assert classify_transformation(before, after) is None, \
            (before, after)


# --- the miner --------------------------------------------------------------


def test_miner_dedups_and_counts_sightings():
    edits = [_edit("e1", "lib.py", "old(x)", "new(x)"),
             _edit("e2", "use.py", "old(y)", "new(y)"),
             _edit("e3", "more.py", "old(z)", "new(z)")]
    # three DIFFERENT old shapes -> three families, one sighting each;
    # agreement is per (kind, old, new), not per kind
    fams, conflicts = mine_families(edits)
    assert not conflicts
    assert len(fams) == 3
    assert all(f.sightings == 1 for f in fams)


def test_miner_counts_consistent_sightings():
    """The SAME old shape migrating to the SAME new shape in two edits
    is two sightings — the multiple-consistent-exemplars signal."""
    edits = [_edit("e1", "a.py", "m.old(x)", "m.new(x)"),
             _edit("e2", "b.py", "m.old(x)", "m.new(x)")]
    fams, conflicts = mine_families(edits)
    assert not conflicts
    assert len(fams) == 1
    assert fams[0].sightings == 2


def test_conflicting_exemplars_decline_the_shape():
    """The law verbatim: the same old shape migrating to TWO different
    news is ambiguity — BOTH decline, and the conflict is reported."""
    edits = [_edit("e1", "a.py", "m.old(x)", "m.new1(x)"),
             _edit("e2", "b.py", "m.old(x)", "m.new2(x)")]
    fams, conflicts = mine_families(edits)
    assert fams == []
    assert len(conflicts) == 1
    assert "2 different shapes" in conflicts[0]


def test_declaration_sync_also_emits_propagation():
    """A def-site signature change is BOTH the decl-sync evidence and
    the propagation evidence — the change reaches the uses."""
    edits = [_edit("e1", "lib.py", "def connect(host):",
                   "def connect(host, port):")]
    fams, conflicts = mine_families(edits)
    assert not conflicts
    kinds = sorted(f.kind for f in fams)
    assert kinds == [DECLARATION_SYNC, SIGNATURE_PROPAGATION]
    prop = next(f for f in fams if f.kind == SIGNATURE_PROPAGATION)
    assert prop.symbol == "connect"


def test_multiline_edits_are_not_mined():
    """v1 mines single-line transformations — a hunk pair is a
    whole-file rewrite wearing the vocabulary."""
    edits = [_edit("e1", "a.py", "old(x)\nold(y)\n",
                   "new(x)\nnew(y)\n")]
    fams, conflicts = mine_families(edits)
    assert fams == [] and conflicts == []


# --- the evidence-law gate --------------------------------------------------


def _member_family(**kw):
    return TransformationFamily(
        kind=kw.pop("kind", MEMBER_SUBSTITUTION),
        old=kw.pop("old", "m.old(x)"), new=kw.pop("new", "m.new(x)"),
        symbol=kw.pop("symbol", "old"), evidence=(), exemplars=(("m.old(x)",
                                                                "m.new(x)"),),
        source_files=kw.pop("source_files", ("lib.py",)),
        sightings=kw.pop("sightings", 1))


def test_gate_two_consistent_sightings_prove_a_rename():
    texts = {"lib.py": "def new(x):\n    return x\n"}
    g = _graph(texts, {}, [], [])
    fam = _member_family(sightings=2)
    proven, ev = family_gate(fam, g, texts)
    assert proven and "2 consistent exemplars" in " | ".join(ev)


def test_gate_single_sighting_with_migrated_callsite_proves():
    """One exemplar + a migrated call site (the branch already uses
    the new shape elsewhere) = the two independent signals. MOVED LAW
    (RR41-02): the scan runs masked and the ledger names WHAT it saw —
    'migrated code use at user.py:1' (the old 'migrated call site(s)'
    vocabulary read prose mentions as code uses)."""
    from capybase.repair_graph import language_for
    texts = {"lib.py": "def new(x):\n    return x\n",
             "user.py": "out = m.new(x)\n"}
    g = _graph(texts, {}, [], [])
    fam = _member_family()
    proven, ev = family_gate(fam, g, texts,
                             language_for_path=language_for)
    assert proven and "migrated code use at user.py:1" in " | ".join(ev)


def test_gate_single_sighting_alone_declines():
    """THE LAW: one exemplar with no corroboration is NOT enough —
    lexical agreement of one sighting authorizes nothing."""
    texts = {"lib.py": "def new(x):\n    return x\n"}
    g = _graph(texts, {}, [], [])
    fam = _member_family()
    proven, ev = family_gate(fam, g, texts)
    assert not proven
    assert "no independent corroborator" in " | ".join(ev)


def test_gate_the_suggestion_alone_stays_insufficient():
    """The suggestion is ONE vote. WITHOUT the structural core it
    proves nothing (the shared-name guard declines even with a
    suggestion); WITH the core it is the draft's third sufficient
    combination ('compiler suggestion + old API disappeared + new API
    exists'); and the core alone without any corroborator declines."""
    texts = {"lib.py": "def new(x):\n    return x\n"}
    g = _graph(texts, {}, [], [])
    fam = _member_family()
    # the core alone, no corroborator: declined
    proven, _ = family_gate(fam, g, texts)
    assert not proven
    # core + suggestion = the draft's sufficient combination
    proven2, ev2 = family_gate(fam, g, texts, suggestion="new")
    assert proven2
    # the suggestion WITHOUT the core (old still defined): declined
    texts3 = {"lib.py": "def new(x):\n    return x\n",
              "other.py": "def old(y):\n    return y\n"}
    g3 = _graph(texts3, {}, [], [])
    proven3, ev3 = family_gate(fam, g3, texts3, suggestion="new")
    assert not proven3 and "shared-name guard" in " | ".join(ev3)


def test_gate_new_shape_symbol_must_exist():
    """The structural core: the new shape's introduced symbol must be
    defined C-side — a transformation to nothing proves nothing."""
    texts = {"lib.py": "def unrelated():\n    pass\n"}
    g = _graph(texts, {}, [], [])
    fam = _member_family(sightings=3)   # sightings cannot save the core
    proven, ev = family_gate(fam, g, texts)
    assert not proven
    assert "not defined in the candidate" in " | ".join(ev)


def test_gate_shared_name_guard_declines_renames():
    """The stale symbol still defined C-side is the model task's shape
    — a whole-word family rewrite would corrupt its other uses."""
    texts = {"lib.py": "def new(x):\n    return x\n",
             "other.py": "def old(y):\n    return y\n"}
    g = _graph(texts, {}, [], [])
    fam = _member_family(sightings=2)
    proven, ev = family_gate(fam, g, texts)
    assert not proven
    assert "shared-name guard" in " | ".join(ev)


def test_gate_arg_shape_families_need_no_new_symbol():
    """Argument-shape families keep the same callee — the core does
    not demand their VARIABLES be 'defined'; corroborators carry it."""
    texts = {"lib.py": "def connect(h, p):\n    pass\n",
             "use.py": "connect(a, b, 8080)\n"}
    g = _graph(texts, {}, [], [])
    fam = TransformationFamily(
        kind=DEFAULT_ARG_INTRODUCTION, old="connect(a)",
        new="connect(a, 8080)", symbol="connect", evidence=(),
        exemplars=(("connect(a)", "connect(a, 8080)"),),
        source_files=("lib.py",), sightings=1)
    proven, ev = family_gate(fam, g, texts)
    assert proven
    # the corroboration is the declaration diff (the def edit) — the
    # use.py call has different argument text, so verbatim matching
    # correctly finds no migrated site
    assert "the declaration diff" in " | ".join(ev)


# --- the applier ------------------------------------------------------------


def test_applier_replaces_all_occurrences_and_names_lines():
    fam = TransformationFamily(
        kind=DEFAULT_ARG_INTRODUCTION, old="connect(a)",
        new="connect(a, 8080)", symbol="connect", evidence=(),
        exemplars=(), source_files=(), sightings=1)
    text = "connect(a)\nother()\nconnect(a)\n"
    new_text, changed, why = apply_family(text, fam)
    assert new_text == "connect(a, 8080)\nother()\nconnect(a, 8080)\n"
    assert changed == (1, 3)
    assert why == ""


def test_applier_declines_absent_and_noop():
    fam = TransformationFamily(
        kind=ARGUMENT_ADDITION, old="connect(a)", new="connect(a, p)",
        symbol="connect", evidence=(), exemplars=(), source_files=(),
        sightings=1)
    assert apply_family("nothing here\n", fam)[0] is None
    fam2 = TransformationFamily(
        kind=ARGUMENT_ADDITION, old="f(x)", new="f(x)",
        symbol="f", evidence=(), exemplars=(), source_files=(),
        sightings=1)
    assert apply_family("f(x)\n", fam2)[0] is None


def test_applier_boundary_guard_rejects_substring_shapes():
    """The S29-273 review's corruption probe: the exact-text replace
    must not match INSIDE an identifier or after a dot-slot — the
    family's evidence is about THIS shape, not its substrings."""
    member = TransformationFamily(
        kind=MEMBER_SUBSTITUTION, old="m.old(x)", new="m.new(x)",
        symbol="old", evidence=(), exemplars=(), source_files=(),
        sightings=2)
    # 'xm' is a DIFFERENT receiver whose name merely ends in m
    nt, _ch, _why = apply_family("xm.old(x)\n", member)
    assert nt is None
    bare = TransformationFamily(
        kind=CALL_RENAME, old="old(x)", new="new(x)",
        symbol="old", evidence=(), exemplars=(), source_files=(),
        sightings=2)
    # an identifier suffix; and a member call the bare family cannot
    # touch (its evidence is about the bare function)
    nt2, _c2, _w2 = apply_family("bold(x)\n", bare)
    assert nt2 is None
    nt3, _c3, _w3 = apply_family("obj.old(x)\n", bare)
    assert nt3 is None
    # legitimate sites still apply: line start, after a space
    nt4, ch4, _w4 = apply_family("old(x)\nreturn old(x)\n", bare)
    assert nt4 == "new(x)\nreturn new(x)\n" and ch4 == (1, 2)


def test_import_family_scope_requires_the_symbol_reference():
    """The S29-273 review's overreach probe: the import family only
    applies to files that actually REFERENCE the transformed symbol —
    an unused import injected into a bystander is not a repair."""
    from capybase.families import mine_families
    edit = _edit("lib.py:1-1", "lib.py", "from tools import Tool",
                 "from tools import Tool, ToolKit")
    texts = {"lib.py": "from tools import Tool, ToolKit\n",
             "caller.py": "from tools import Tool\n\n"
                          "x = ToolKit()\n",
             "bystander.py": "def shout(s):\n    return s.upper()\n"}
    g = _graph(texts, {}, [edit], [])
    fams, _ = mine_families([edit])
    assert len(fams) == 1 and fams[0].kind == IMPORT_UPDATE
    fam = fams[0]
    # the gate proves via 2b: the symbol is referenced in caller.py
    # without the transformed import
    proven, ev = family_gate(fam, g, texts)
    assert proven, ev
    assert "referenced in caller.py without" in " | ".join(ev)
    # the applier is symbol-blind (pure) — caller.py gets the line,
    # the bystander would too; the M4 loop enforces the reference
    # requirement, pinned here at the loop level:
    from capybase.cluster_repair import attempt_cluster_repairs as acr
    diag = Diagnostic(tool="python", symbol="ToolKit", path="caller.py",
                      line=3, message="name 'ToolKit' is not defined")
    g2 = _graph(texts, {}, [edit], [diag])
    cluster = extract_repair_cluster(
        g2, "D0:caller.py:ToolKit", candidate_texts=texts)
    # RR44-26: UNCONDITIONAL + two-directional — the old `if cluster is
    # not None:` guard let a cluster-extraction regression silently
    # skip the whole pin, and the lone negative assert passed vacuously
    # when the mechanism was silenced (files empty).
    assert cluster is not None, "the cluster must extract (loop-level law)"
    apps = acr(cluster, graph=g2, candidate_texts=texts,
               target_texts={}, diagnostics=[diag])
    files = {a.file for a in apps if a.mechanism ==
             "family_import_update"}
    assert "caller.py" in files, (
        "the import-family mechanism must APPLY to the caller")
    assert "bystander.py" not in files


def test_applier_import_update_replaces_stale_or_injects():
    fam = TransformationFamily(
        kind=IMPORT_UPDATE, old="from tools import Tool",
        new="from tools import Tool, ToolKit", symbol="ToolKit",
        evidence=(), exemplars=(), source_files=(), sightings=1)
    # the stale line present -> replaced in place
    new_text, changed, _ = apply_family("import os\n"
                                        "from tools import Tool\n"
                                        "use_tool()\n", fam)
    assert "from tools import Tool, ToolKit" in new_text
    assert changed == (2,)
    # absent -> injected after the last import line
    new_text2, changed2, _ = apply_family("import os\nuse_tool()\n", fam)
    assert new_text2.splitlines()[1] == "from tools import Tool, ToolKit"
    assert changed2 == (2,)


# --- the M4 integration -----------------------------------------------------


def test_m4_repairs_a_stale_call_the_renames_cannot():
    """The arc's actual gain, honestly scoped to v1's exact-text
    doctrine: the candidate migrated one caller (the exemplar pair
    connect('h') -> connect('h', 5432) mined verbatim from its edit)
    and changed the def (the declaration diff); a second caller with
    the IDENTICAL stale call text is repaired deterministically.
    M1/M2 decline (the name still exists; no rename), M3 declines."""
    def_edit = _edit("lib.py:1-1", "lib.py", "def connect(host):",
                     "def connect(host, port):")
    call_edit = _edit("caller1.py:2-2", "caller1.py",
                      "return connect('h')",
                      "return connect('h', 5432)")
    texts = {"lib.py": "def connect(host, port):\n    return host\n",
             "caller1.py": "def run1():\n    return connect('h', 5432)\n",
             "caller2.py": "def run2():\n    return connect('h')\n"}
    targets = {"lib.py": "def connect(host):\n    return host\n",
               "caller1.py": "def run1():\n    return connect('h')\n",
               "caller2.py": texts["caller2.py"]}
    diag = Diagnostic(tool="python", symbol="connect", path="caller2.py",
                      line=2,
                      message="connect() missing 1 required positional "
                              "argument: 'port'")
    g = _graph(texts, targets, [def_edit, call_edit], [diag])
    cluster = extract_repair_cluster(
        g, "D0:caller2.py:connect", candidate_texts=texts)
    apps = attempt_cluster_repairs(cluster, graph=g,
                                   candidate_texts=texts,
                                   target_texts=targets,
                                   diagnostics=[diag])
    assert len(apps) == 1
    a = apps[0]
    assert a.file == "caller2.py"
    # a literal added argument classifies as the default-intro family
    assert a.mechanism == "family_default_arg_introduction"
    assert "return connect('h', 5432)" in a.new_text
    joined = " | ".join(a.evidence)
    assert "exemplar from attributed edit caller1.py:2-2" in joined
    assert "the declaration diff" in joined


def test_m4_the_law_holds_in_the_loop():
    """The same shape WITHOUT corroboration declines in the loop: the
    call-shape family mined from one call-site edit, no def change, no
    migrated site, no suggestion -> no application at all."""
    call_edit = _edit("caller1.py:2-2", "caller1.py",
                      "return connect('h')",
                      "return connect('h', 5432)")
    texts = {"lib.py": "def connect(host):\n    return host\n",
             "caller1.py": "def run1():\n    return connect('h', 5432)\n",
             "caller2.py": "def run2():\n    return connect('h')\n"}
    targets = {"lib.py": texts["lib.py"],
               "caller1.py": "def run1():\n    return connect('h')\n",
               "caller2.py": texts["caller2.py"]}
    diag = Diagnostic(tool="python", symbol="connect", path="caller2.py",
                      line=2,
                      message="connect() missing 1 required positional "
                              "argument: 'port'")
    g = _graph(texts, targets, [call_edit], [diag])
    cluster = extract_repair_cluster(
        g, "D0:caller2.py:connect", candidate_texts=texts)
    apps = attempt_cluster_repairs(cluster, graph=g,
                                   candidate_texts=texts,
                                   target_texts=targets,
                                   diagnostics=[diag])
    assert apps == []


def test_m4_produces_at_most_one_app_per_file():
    """The composable-writer doctrine at the family layer: two proven
    families matching the same file is ambiguity — the file declines
    entirely (no clobber, ever)."""
    from capybase.families import mine_families as mf
    edits = [_edit("e1", "lib.py", "m.old(x)", "m.new(x)"),
             _edit("e2", "other.py", "m.old(x)", "m.also(x)")]
    fams, conflicts = mine_families(edits)
    assert fams == [] and len(conflicts) == 1   # conflict declines both


# ---------------------------------------------------------------------------
# P62 (S29-253's M6-B): ANTI-UNIFICATION — the proven family's exemplar
# generalizes into a typed pattern; execution stays deterministic.
# ---------------------------------------------------------------------------

def _fam(kind, old, new, symbol, sightings=1, source=("lib.py",)):
    return TransformationFamily(kind=kind, old=old, new=new,
                                symbol=symbol, evidence=(),
                                exemplars=((old, new),),
                                source_files=source,
                                sightings=sightings)


def test_pattern_generalizes_the_p61_gap():
    """The headline: the exact-text doctrine could not repair a site
    whose own arguments differ from the exemplar's — the pattern
    captures them; the API-determined added literal stays literal."""
    from capybase.families import (
        DEFAULT_ARG_INTRODUCTION, apply_pattern, pattern_from_family)
    fam = _fam(DEFAULT_ARG_INTRODUCTION, "connect('h')",
               "connect('h', 5432)", "connect")
    pat = pattern_from_family(fam)
    assert pat is not None
    assert pat.old == "connect($a1)"
    assert pat.new == "connect($a1, 5432)"
    nt, ch, pairs, why = apply_pattern("return connect('other')", pat)
    assert nt == "return connect('other', 5432)"
    assert ch == (1,)
    assert pairs == (("connect('other')", "connect('other', 5432)"),)


def test_pattern_member_receiver_generalizes():
    from capybase.families import (
        MEMBER_SUBSTITUTION, apply_pattern, pattern_from_family)
    pat = pattern_from_family(
        _fam(MEMBER_SUBSTITUTION, "m.old(x)", "m.new(x)", "old"))
    assert pat.old == "$recv.old($a1)"
    assert pat.new == "$recv.new($a1)"
    nt, _c, _p, _w = apply_pattern("v = obj.old(k)", pat)
    assert nt == "v = obj.new(k)"


def test_pattern_def_sync_keeps_the_new_param_name():
    from capybase.families import (
        DECLARATION_SYNC, apply_pattern, pattern_from_family)
    pat = pattern_from_family(
        _fam(DECLARATION_SYNC, "def connect(host):",
             "def connect(host, port):", "connect"))
    assert pat.new == "def connect($a1, port):"
    nt, _c, _p, _w = apply_pattern("def connect(some_name):", pat)
    assert nt == "def connect(some_name, port):"


def test_pattern_deletion_keeps_the_dropped_argument():
    from capybase.families import (
        ARGUMENT_DELETION, apply_pattern, pattern_from_family)
    pat = pattern_from_family(
        _fam(ARGUMENT_DELETION, "f(x, 5432)", "f(x)", "f"))
    assert pat.old == "f($a1, 5432)"      # the dropped arg is literal
    nt, _c, _p, _w = apply_pattern("f(w, 5432)", pat)
    assert nt == "f(w)"


def test_pattern_reordering_permutes_variables():
    from capybase.families import (
        ARGUMENT_REORDERING, apply_pattern, pattern_from_family)
    pat = pattern_from_family(
        _fam(ARGUMENT_REORDERING, "f(a, b)", "f(b, a)", "f"))
    assert pat.new == "f($a2, $a1)"
    nt, _c, _p, _w = apply_pattern("f(x, y)", pat)
    assert nt == "f(y, x)"                # NOT the exemplar's own args


def test_pattern_wrapper_nests_the_generalized_shape():
    from capybase.families import (
        WRAPPER, apply_pattern, pattern_from_family)
    pat = pattern_from_family(_fam(WRAPPER, "f(x)", "g(f(x))", "f"))
    assert pat.old == "f($a1)" and pat.new == "g(f($a1))"
    nt, _c, _p, _w = apply_pattern("h(f(z))", pat)
    assert nt == "h(g(f(z)))"


def test_pattern_never_invents_a_call_argument():
    """The safety rail: a NON-LITERAL added call argument is that
    site's own variable — generalizing it would invent a name at the
    repaired site. The construction declines; exact-text only."""
    from capybase.families import ARGUMENT_ADDITION, pattern_from_family
    assert pattern_from_family(
        _fam(ARGUMENT_ADDITION, "f(x)", "f(x, ctx)", "f")) is None
    assert pattern_from_family(
        _fam(ARGUMENT_ADDITION, "f(x)", "f(x, config['k'])", "f")) \
        is None


def test_pattern_declines_var_with_no_capture_source():
    from capybase.families import (
        ARGUMENT_ADDITION, apply_pattern, pattern_from_family)
    # constructed directly: $a9 in new, absent from old — no source
    from capybase.families import TransformationPattern as TP
    bad = TP(kind=ARGUMENT_ADDITION, old="f($a1)", new="f($a1, $a9)",
             symbol="f", variables=("$a1", "$a9"), source="hand",
             family_old="f(x)", family_new="f(x, y)")
    # apply_pattern's guard: the matcher captures only $a1; $a9 has
    # no capture -> the substitution must not silently emit '$a9'
    nt, _c, _p, why = apply_pattern("f(1)", bad)
    assert nt is None or "$a9" not in (nt or "")


def test_pattern_match_disciplines():
    """Empty captures, inconsistent repeats, and boundary-adjacent
    junk all decline the WHOLE application (no partial shapes)."""
    from capybase.families import DEFAULT_ARG_INTRODUCTION, apply_pattern, \
        pattern_from_family
    pat = pattern_from_family(
        _fam(DEFAULT_ARG_INTRODUCTION, "connect('h')",
             "connect('h', 5432)", "connect"))
    # an empty argument is not an instance
    assert apply_pattern("connect()", pat)[0] is None
    # a comma-carrying string cannot be captured simply -> no match
    assert apply_pattern("connect(\"a,b\")", pat)[0] is None
    # the boundary guard: an identifier suffix is not the callee
    assert apply_pattern("xconnect('h')", pat)[0] is None
    # a legitimate site beside noise still applies
    nt, ch, _p, _w = apply_pattern("connect('a')\nnoise\n", pat)
    assert nt == "connect('a', 5432)\nnoise\n" and ch == (1,)


def test_pattern_mints_and_applies_a_real_rename():
    # RR44-24: RENAMED — this seat always pinned a SUCCESSFUL rename
    # application; the old noop-decline name claimed the opposite law
    # (pinned nowhere for the minter until now).
    from capybase.families import (
        CALL_RENAME, apply_pattern, pattern_from_family)
    pat = pattern_from_family(_fam(CALL_RENAME, "old(x)", "new(x)", "old"))
    assert pat is not None
    assert apply_pattern("old(x)\n", pat)[0] == "new(x)\n"


def test_pattern_identity_family_never_mints():
    """RR44-24 (RF-912): the minter declines o == n after the strip —
    the identity belt apply_family (:654) and the miner already carry;
    a hand-built or coincidental identical pair cannot mint an
    identity pattern past them."""
    from capybase.families import CALL_RENAME, pattern_from_family
    assert pattern_from_family(
        _fam(CALL_RENAME, "old(x)", "old(x)", "old")) is None


def test_pattern_never_renames_definition_parameters():
    """The S29-275 review's corruption probe: an annotation-style def
    family (def count(n): -> def count(n: int):) must NOT generalize —
    the equal-count-differing branch would rename the site's parameter
    while its body still uses the old name. The construction declines;
    the family stays exact-text."""
    from capybase.families import DECLARATION_SYNC, pattern_from_family
    assert pattern_from_family(
        _fam(DECLARATION_SYNC, "def count(n):", "def count(n: int):",
             "count")) is None


def test_pattern_captures_do_not_span_lines():
    """A multiline call site is not a simple instance: the capture
    class excludes newlines, so the site declines instead of being
    collapsed (which would also under-report the changed lines)."""
    from capybase.families import (
        DEFAULT_ARG_INTRODUCTION, apply_pattern, pattern_from_family)
    pat = pattern_from_family(
        _fam(DEFAULT_ARG_INTRODUCTION, "connect('h')",
             "connect('h', 5432)", "connect"))
    nt, _c, _p, _w = apply_pattern(
        "x = connect(\n    'other'\n)\n", pat)
    assert nt is None


def test_pattern_ownership_receivers_stay_literal():
    """The receivers ARE the ownership transformation (A.f -> B.f):
    literal on both sides — the generalizer used to make the pattern
    an identity no-op. Other receivers are untouched."""
    from capybase.families import (
        OWNERSHIP_MOVE, apply_pattern, pattern_from_family)
    pat = pattern_from_family(_fam(OWNERSHIP_MOVE, "a.f(x)", "b.f(x)",
                                   "f"))
    assert pat is not None
    assert pat.old == "a.f($a1)" and pat.new == "b.f($a1)"
    assert apply_pattern("r = a.f(3)", pat)[0] == "r = b.f(3)"
    assert apply_pattern("r = z.f(3)", pat)[0] is None


def test_m4_pattern_fallback_repairs_the_differing_site():
    """The arc's headline in the loop: caller2's call text DIFFERS
    from the exemplar's ('other' vs 'h') — the exact family declines,
    the PROVEN family's pattern repairs it, the mechanism says so,
    and the concrete pairs ride for the obligation guard."""
    def_edit = _edit("lib.py:1-1", "lib.py", "def connect(host):",
                     "def connect(host, port):")
    call_edit = _edit("caller1.py:2-2", "caller1.py",
                      "return connect('h')",
                      "return connect('h', 5432)")
    texts = {"lib.py": "def connect(host, port):\n    return host\n",
             "caller1.py": "def run1():\n    return connect('h', 5432)\n",
             "caller2.py": "def run2():\n    return connect('other')\n"}
    targets = {"lib.py": "def connect(host):\n    return host\n",
               "caller1.py": "def run1():\n    return connect('h')\n",
               "caller2.py": texts["caller2.py"]}
    diag = Diagnostic(tool="python", symbol="connect", path="caller2.py",
                      line=2,
                      message="connect() missing 1 required positional "
                              "argument: 'port'")
    g = _graph(texts, targets, [def_edit, call_edit], [diag])
    cluster = extract_repair_cluster(
        g, "D0:caller2.py:connect", candidate_texts=texts)
    apps = attempt_cluster_repairs(cluster, graph=g,
                                   candidate_texts=texts,
                                   target_texts=targets,
                                   diagnostics=[diag])
    assert len(apps) == 1
    a = apps[0]
    assert a.mechanism == "pattern_default_arg_introduction"
    assert "return connect('other', 5432)" in a.new_text
    # the obligation guard's concrete pairs carry the SITE's own
    # matched shape (the pattern inherits the exemplar's statement
    # context, so the pair is the full line)
    assert ("return connect('other')",
            "return connect('other', 5432)") in a.rewrites
    # the retained exemplar ledger still rides
    assert "exemplar from attributed edit caller1.py:2-2" in \
        " | ".join(a.evidence)


def test_m4_exact_family_still_wins_over_the_pattern():
    """When the site matches the exemplar VERBATIM, the exact-text
    family applies (mechanism family_*); the pattern is only the
    fallback for differing sites."""
    def_edit = _edit("lib.py:1-1", "lib.py", "def connect(host):",
                     "def connect(host, port):")
    call_edit = _edit("caller1.py:2-2", "caller1.py",
                      "return connect('h')",
                      "return connect('h', 5432)")
    texts = {"lib.py": "def connect(host, port):\n    return host\n",
             "caller1.py": "def run1():\n    return connect('h', 5432)\n",
             "caller2.py": "def run2():\n    return connect('h')\n"}
    targets = {"lib.py": "def connect(host):\n    return host\n",
               "caller1.py": "def run1():\n    return connect('h')\n",
               "caller2.py": texts["caller2.py"]}
    diag = Diagnostic(tool="python", symbol="connect", path="caller2.py",
                      line=2,
                      message="connect() missing 1 required positional "
                              "argument: 'port'")
    g = _graph(texts, targets, [def_edit, call_edit], [diag])
    cluster = extract_repair_cluster(
        g, "D0:caller2.py:connect", candidate_texts=texts)
    apps = attempt_cluster_repairs(cluster, graph=g,
                                   candidate_texts=texts,
                                   target_texts=targets,
                                   diagnostics=[diag])
    assert len(apps) == 1
    assert apps[0].mechanism == "family_default_arg_introduction"


def test_rr_n53_injection_respects_leading_meta_region():
    """RR-N-53: with NO import lines, the old fallback inserted at
    line 0 — displacing the shebang (breaking kernel resolution and
    the coding pragma), landing before #![no_std] (rustc E0753) and
    outside C include guards (duplicate definitions on re-inclusion).
    The shared law (member_lookup's leading-meta scan): after the
    meta region; an OUTER attribute breaks the scan (S30-114b —
    inserting between #[derive] and its struct orphans it)."""
    fam = TransformationFamily(
        kind=IMPORT_UPDATE, old="from tools import Tool",
        new="from tools import Tool, ToolKit", symbol="ToolKit",
        evidence=(), exemplars=(), source_files=(), sightings=1)
    # python: after shebang + coding pragma
    nt, ch, _ = apply_family(
        "#!/usr/bin/env python3\n# -*- coding: utf-8 -*-\nuse_tool()\n",
        fam)
    out = nt.splitlines()
    assert out[0] == "#!/usr/bin/env python3"
    assert out[1] == "# -*- coding: utf-8 -*-"
    assert out[2] == "from tools import Tool, ToolKit"
    assert ch == (3,)
    # rust: after inner docs and #![no_std] (E0753 avoided)
    nt2, _, _ = apply_family(
        "//! Crate docs.\n#![no_std]\npub fn f() {}\n", fam)
    out2 = nt2.splitlines()
    assert out2[0] == "//! Crate docs."
    assert out2[1] == "#![no_std]"
    assert out2[2] == "from tools import Tool, ToolKit"
    # C: INSIDE the include guard (after #define)
    nt3, _, _ = apply_family(
        "#ifndef UTIL_H\n#define UTIL_H\nvoid f(void);\n#endif\n", fam)
    out3 = nt3.splitlines()
    assert out3[0] == "#ifndef UTIL_H"
    assert out3[1] == "#define UTIL_H"
    assert out3[2] == "from tools import Tool, ToolKit"
    # an OUTER attribute heads the first item: the insertion lands
    # BEFORE it — never between the attribute and its item
    nt4, _, _ = apply_family(
        "#[derive(Debug)]\npub struct S {\n    x: u32,\n}\n", fam)
    out4 = nt4.splitlines()
    assert out4[0] == "from tools import Tool, ToolKit"
    assert out4[1] == "#[derive(Debug)]"
    assert out4[2] == "pub struct S {"


def test_rr18_06_the_fill_grammar_is_the_guard_it_claims():
    """RR18-06 (fails pre-fix): the fill grammar — documented as
    'no newlines, semicolons, commas, or assignment operators ...
    the grammar IS the guard' — admitted 'cfg\\n' (the '$' anchor
    matches before a final newline) and 'cfg(a, b)' / 'g(x; y)' /
    'f(a=1)' (the call interior forbade only parens and newlines):
    multi-argument and keyword payloads from model output flowed
    verbatim into every rewritten site. fullmatch now, with , ; =
    excluded from the call interior; plan_rungs imports the ONE
    regex instead of carrying a verbatim copy that could drift."""
    import importlib
    fam = importlib.import_module("capybase.families")
    pr = importlib.import_module("capybase.plan_rungs")
    bad = ["cfg\n", "cfg(a, b)", "g(x; y)", "f(a=1)", "x = 1\ny"]
    for v in bad:
        assert not fam._FILL_VALUE_RE.fullmatch(v), v
        assert not pr._FILL_VALUE_RE.fullmatch(v), v   # one source
    good = ["plain", "a.b[0]", "call(x)", "obj.method(arg)"]
    for v in good:
        assert fam._FILL_VALUE_RE.fullmatch(v), v
    assert pr._FILL_VALUE_RE is fam._FILL_VALUE_RE


def test_rr18_08_split_args_brackets_and_escapes():
    """RR18-08 (fails pre-fix): _split_args counted '<'/'>' as
    brackets — every comparison/shift argument (a < b, c) opened a
    phantom depth that never closed and collapsed two arguments
    into one, mis-aligning every mined family; and quote tracking
    ignored escapes — the literal 'a\\\\"b, c' ended at the escaped
    quote and the interior comma split the argument. Brackets only
    now (the RR17-63 stance: a language-agnostic splitter declines
    the comparison/generic ambiguity — map<K, V> interiors are the
    documented residual), and escapes are honored."""
    from capybase.families import _split_args
    assert _split_args("a < b, c") == ["a < b", "c"]
    assert _split_args("f(x), g(y)") == ["f(x)", "g(y)"]
    assert _split_args("arr[0], b") == ["arr[0]", "b"]
    assert _split_args('"a,b", c') == ['"a,b"', "c"]
    assert _split_args(r'"say \"hi\", now", x') == \
        [r'"say \"hi\", now"', "x"]


def test_rr18_09_python_aware_insertion_anchor():
    """RR18-09 (fails pre-fix): python has no braces, and the
    top-level pattern's ^\\s* made every INDENTED import/from
    inside a function or try: block count as top-level — the
    insertion landed mid-body (an IndentationError the injection's
    own verifier then rejected, losing the repair); and the
    no-import fallback stopped AT a module docstring, so the
    injected import landed ABOVE it and __doc__ silently became
    None. import/use/from now require column 0 (#include keeps
    tolerant preprocessor whitespace), and a leading docstring
    rides the meta region."""
    from capybase.families import import_insert_at
    fn_import = ("import os\n\n"
                 "def f():\n"
                 "    from json import dumps\n"
                 "    return dumps({})\n").splitlines()
    assert import_insert_at(fn_import) == 1        # pre-fix: 4
    one_line = '"""Only a docstring."""\n\ndef f():\n    pass\n'
    assert import_insert_at(one_line.splitlines()) >= 1  # pre: 0
    assert import_insert_at(one_line.splitlines()) <= 2
    multi = '"""\nMulti-line\ndoc\n"""\n\ndef f():\n    pass\n'
    assert import_insert_at(multi.splitlines()) == 4      # pre: 0
    shebang = ('#!/usr/bin/env python\n# -*- coding: utf-8 -*-\n'
               '"""Doc."""\nx = 1\n')
    assert import_insert_at(shebang.splitlines()) == 3
    c_head = '#include <a.h>\n\nint f(void) { return 0; }\n'
    assert import_insert_at(c_head.splitlines()) == 1


def test_rr24_74_argument_wrapped_wrappers_gate_and_pattern():
    """RR24-74 (fails pre-fix on both legs): _introduced_symbol
    returned the UNCHANGED outer callee for an argument-wrapped
    WRAPPER (send(msg) -> send(encode(msg)) introduced 'send' — a
    symbol that always exists, so family_gate admitted families
    whose wrapper 'encode' exists nowhere), and pattern_from_family
   's n.find(o) substring assumption returned None for every
    argument-wrapped shape (P62 starved). The inner wrapper is the
    introduced symbol; the pattern composes positionally."""
    from capybase.families import (TransformationFamily, WRAPPER,
                                   _introduced_symbol, family_gate,
                                   pattern_from_family)

    f = TransformationFamily(kind=WRAPPER, symbol="send",
                             old="send(msg)",
                             new="send(encode(msg))",
                             evidence=2, exemplars=(),
                             source_files=("a.py",))
    assert _introduced_symbol(f) == "encode"

    class Graph:
        def __init__(self, have):
            self.have = have

        def files_defining_in_candidate(self, s):
            return {"a.py"} if s in self.have else set()

    # the gate now REFUSES when the wrapper is undefined
    ok, why = family_gate(f, Graph({"send"}),
                          {"a.py": "def send(x): pass\n"})
    assert ok is False and any("encode" in w for w in why)
    # and admits when it exists
    ok2, _ = family_gate(f, Graph({"send", "encode"}),
                         {"a.py": "def send(x): pass\n"})
    assert ok2 is True

    # the P62 pattern materializes for the argument-wrapped shape
    pat = pattern_from_family(f)
    assert pat is not None
    assert pat.old == "send($a1)"
    assert pat.new == "send(encode($a1))"

    # the TRUE outer wrap is unchanged (the old law)
    g2 = TransformationFamily(kind=WRAPPER, symbol="send",
                              old="send(msg)",
                              new="wrap(send(msg))",
                              evidence=2, exemplars=(),
                              source_files=("a.py",))
    assert _introduced_symbol(g2) == "wrap"
    assert pattern_from_family(g2).new == "wrap(send($a1))"
