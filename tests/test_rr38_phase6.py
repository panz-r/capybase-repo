"""Round 38 (REVIEW-REPORT-26) Phase 6 pins (part 1) — the parser
identity tier (RF-763/764's mini-phase).

RR38-44: the multi-declarand extractor's naive comma split — its own
comment promises the conservative [] fallback for generics and never
takes it; a generic-typed field mints a PHANTOM field beside the
real one.

RR38-45: multi-declarand EXTRAS append to the module list while the
first declarand rides the container's children — `int x, y;` splits
across scope levels and the two enumeration views disagree.

RR38-46: enclosing_container's parent walk matches the NON-UNIQUE
(kind, name) identity first-come-first-served — the wrong class is
returned for same-named methods.

RR38-58: a duplicated endswith(")&") literal — the glued C++ &&
ref-qualifier never strips and the method disappears.

RR38-59: expression-body members emit at TOP level with FUNCTION
kind — the Kotlin idiom's own scanner mis-scopes its primary shape.

RR38-60: the Go interface-body check is raw substring containment —
an identifier embedding "interface" mints a phantom method.
"""


def test_rr38_44_generic_type_prefix_no_phantom_field():
    """Red pre-fix: the naive split tore `Map<String, Integer> cache;`
    INSIDE the generic — the type fragment cleaned to `Map`, passed
    the ident test, and a phantom field rode the entity grids."""
    from capybase.adapters.abstract_parser import (
        _typed_field_name_from_buf)
    got = _typed_field_name_from_buf(
        "Map<String, Integer> cache;", "java")
    assert "Map" not in got                        # pre-fix: ['Map', ...]
    got2 = _typed_field_name_from_buf(
        "std::map<int, int> g_index, g_seen;", "cpp")
    assert "std" not in got2
    assert set(got2) >= {"g_index", "g_seen"}      # real declarands
    # the plain multi-declarand shape still works
    assert _typed_field_name_from_buf("int x, y;", "java") == ["x", "y"]


def test_rr38_45_extras_are_container_children():
    """Red pre-fix: `int x, y;` inside a class emitted x as the
    class's child and y at TOP level with a span INSIDE the class —
    whole-module enumeration saw y and not x, container-scoped the
    inverse (a false drop → coverage-gate failure on a correct
    merge; the resolver could splice the full statement twice)."""
    from capybase.adapters.abstract_parser import parse_family_a
    ir = parse_family_a(
        "class C {\n"
        "    int x, y;\n"
        "}\n", "java")
    (cls,) = ir.units
    field_names = {c.name for c in cls.children}
    assert field_names == {"x", "y"}               # pre-fix: y leaks
    top_field_names = {u.name for u in ir.units
                       if u.kind == "field"}
    assert top_field_names == set()                # pre-fix: {'y'}


def test_rr38_46_container_walk_matches_by_span():
    """Red pre-fix: identity (kind, name) is NOT unique — the module's
    own has_duplicate_identities exists for it — and the walk returned
    the FIRST container whose child identity matched, not the one
    whose span holds the anchor."""
    from capybase.adapters.abstract_parser import (
        enclosing_container, parse_family_a)
    ir = parse_family_a(
        "class B {\n"
        "    void handle() {}\n"
        "}\n"
        "class A {\n"
        "    void handle() {}\n"
        "}\n", "java")
    # anchor inside A's handle (row 4, the method's line)
    got = enclosing_container(ir, (4, 4))
    assert got is not None and got.name == "A"     # pre-fix: B


def test_rr38_58_glued_ref_qualifier_strips():
    """Red pre-fix: both endswith alternatives were ")&" — the glued
    C++ && ref-qualifier matched neither, rstrip never ran, and the
    method silently disappeared from the parse."""
    from capybase.adapters.abstract_parser import (
        _strip_trailing_qualifier_run, parse_family_a)
    toks = _strip_trailing_qualifier_run(["void", "f()&&"])
    assert toks[-1].endswith(")") and not toks[-1].endswith("&")
    ir = parse_family_a(
        "class W { void f()&& { } void g() { } }\n", "cpp")
    (cls,) = ir.units
    assert {c.name for c in cls.children} == {"f", "g"}


def test_rr38_59_expression_body_members_are_container_children():
    """Red pre-fix: the line-scan matched `fun ...` at ANY indentation
    and appended to the module list with the pattern's fixed FUNCTION
    kind — every Kotlin expression-body member mis-scoped out of its
    class, and two same-named members minted duplicate top-level
    identities (has_duplicate_identities declines the merge)."""
    from capybase.adapters.abstract_parser import parse_family_a
    ir = parse_family_a(
        "class Repo {\n"
        "    fun size(): Int = items.size\n"
        "}\n", "kotlin")
    (cls,) = ir.units
    assert [c.name for c in cls.children] == ["size"]  # pre-fix: []
    assert [u.name for u in ir.units if u.kind == "function"] == []


def test_rr38_60_go_interface_check_is_token_bounded():
    """Red pre-fix: raw substring containment — a struct named
    interfaceCache minted a phantom `method func` off its
    function-typed field."""
    from capybase.adapters.abstract_parser import parse_family_a
    ir = parse_family_a(
        "type interfaceCache struct {\n"
        "    cb func(x int) error\n"
        "    n int\n"
        "}\n", "go")
    flat = str(ir.units)
    assert "func" not in {
        c.name for u in ir.units for c in u.children}
    # control: a real interface's method emits
    ir2 = parse_family_a(
        "type Reader interface {\n"
        "    Read() error\n"
        "}\n", "go")
    (iface,) = ir2.units
    assert any(c.name == "Read" for c in iface.children)
    _ = flat


def test_rr38_47_vector_cache_keys_on_the_model_axis(tmp_path):
    """Red pre-fix: the cache keyed on CONTENT alone — an embeddings-
    model swap served the warm cache's vectors forever (zero re-
    embeds): wrong-space few-shot evidence from the old model."""
    from capybase.memory.vector_index import (
        InMemoryCache, build_cached_vectors)

    class Embedder:
        def __init__(self, model, dim):
            self.model = model
            self.dim = dim
            self.calls = 0

        def embed(self, texts):
            self.calls += len(texts)
            return [[float(self.dim)] * self.dim for _ in texts]

    cache = InMemoryCache()
    e1 = Embedder("old-model", 4)
    sigs = ["sig-a", "sig-b"]
    from capybase.memory.vector_index import content_key
    keys = [content_key(*["x"] * 3, "r" + str(i), model="old-model")
            for i in range(2)]
    v1, k1 = build_cached_vectors(cache, e1, sigs, keys)
    assert e1.calls == 2 and len(v1) == 2
    e2 = Embedder("new-model", 4)
    keys2 = [content_key(*["x"] * 3, "r" + str(i), model="new-model")
             for i in range(2)]
    v2, k2 = build_cached_vectors(cache, e2, sigs, keys2)
    assert e2.calls == 2                      # pre-fix: 0 (stale serve)
    assert v2[0][0] == 4.0
    # the old-model keys no longer serve for the new model
    assert set(k2) == set(keys2)


def test_rr38_50_store_labels_are_strict(tmp_path):
    """Red pre-fix: from_dict coerced every label with str() — a
    MISSING outcome defaulted to "accepted" (a fabricated POSITIVE
    few-shot teaching the merge model) and a coerced label vanished
    from both corpora while __len__ still counted it."""
    import json
    from capybase.memory.store import ExperienceStore
    store = ExperienceStore(tmp_path / "mem.jsonl")
    good = {"example": {"summary": "sum", "base": "b", "current": "c",
                        "replayed": "r", "resolved": "s"},
            "outcome": "rejected"}
    missing = dict(good, example=dict(good["example"],
                                       resolved="s2"))
    del missing["outcome"]
    nonstr = dict(good, example=dict(good["example"],
                                      resolved="s3"),
                  outcome=123)
    with open(tmp_path / "mem.jsonl", "w", encoding="utf-8") as fh:
        fh.write(json.dumps(good) + "\n")
        fh.write(json.dumps(missing) + "\n")
        fh.write(json.dumps(nonstr) + "\n")
    rows = list(store)
    outcomes = [r.outcome for r in rows]
    assert "accepted" not in outcomes          # pre-fix: fabricated
    assert outcomes == ["rejected"]
    assert store.count_unreadable() == 2        # named, never silent


def test_rr38_63_null_index_raises_the_named_error():
    """Red pre-fix: the sort ran BEFORE the validation — a present-
    but-null index hit None < None and escaped as an undocumented
    TypeError instead of the named RuntimeError."""
    from capybase.memory.embeddings import OpenAIEmbeddingsClient
    from capybase.config import ModelConfig
    client = OpenAIEmbeddingsClient(ModelConfig())
    import urllib.request
    import urllib.error
    from types import SimpleNamespace

    class FakeResp:
        headers = {"Content-Type": "application/json"}
        status = 200

        def read(self):
            import json as _j
            return _j.dumps({"data": [
                {"index": None, "embedding": [0.1]},
                {"index": None, "embedding": [0.2]}],
            }).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    orig = urllib.request.urlopen
    urllib.request.urlopen = lambda *a, **k: FakeResp()
    try:
        import pytest as _pytest
        with _pytest.raises(RuntimeError, match="bad index"):
            client.embed(["x", "y"])
    finally:
        urllib.request.urlopen = orig


def test_rr38_64_model_typo_is_not_a_capability_verdict():
    """Red pre-fix: `A or (B and C)` precedence stamped ANY
    "embedding ... not" HTTP error as endpoint-unsupported — a model-
    name typo became a permanent capability verdict and retrieval
    silently degraded to BM25 indefinitely."""
    from capybase.memory.embeddings import _looks_unsupported
    typo = {"error": {"message":
                      "model text-embedding-3-smal not found"}}
    assert _looks_unsupported(typo) is False    # pre-fix: True
    genuine = {"error": {"message":
                         "This endpoint does not support embeddings"}}
    assert _looks_unsupported(genuine) is True
    genuine2 = {"error": {"message": "embeddings not supported here"}}
    assert _looks_unsupported(genuine2) is True


def test_rr38_52_partial_salvage_routes_degraded():
    """Red pre-fix: the consumer read the atomizer's partial-salvage
    warning only inside `if not claims:` — a PARTIAL salvage enforced
    its truncated claim set as the full proposition set with zero
    telemetry (no skip event, no degraded latch): the exact threat
    RR35-05 landed the warning to expose. The routing-law pin: the
    warns gate must sit OUTSIDE (before) the empty-claims gate."""
    import inspect
    from capybase import jury_pipeline
    from capybase.comment_claims import parse_atomized_claims_verbose
    src = inspect.getsource(jury_pipeline)
    # the warns branch precedes the bare empty-claims fallthrough
    warns_pos = src.index("if _atom_warns")
    claims_pos = src.index("if not claims:")
    assert warns_pos < claims_pos, (
        "partial salvage must route degraded BEFORE the empty-claims "
        "gate (pre-fix: every _atom_warns read sat inside it)")
    # the producer's warning exists for the partial shape
    claims, warns = parse_atomized_claims_verbose(
        '''{"claims": [{"text": "c1"}, {"index": 2}]}''', "L1", [])
    assert claims and warns


def test_rr38_53_numpy_params_indent_law():
    """Red pre-fix: the params leg matched EVERY body line while the
    raises leg carries the base-indent continuation law — a
    `default: 30` description continuation became a phantom parameter
    and the faithful docstring rewrite was condemned."""
    from capybase.adapters.docstring_parser import parse_docstring_params
    doc = ('Summary line.\n\n'
           'Parameters\n'
           '----------\n'
           'x : int\n'
           '    How long to wait.\n'
           '    default: 30\n')
    info = parse_docstring_params(doc, "python")
    assert info.params == {"x"}              # pre-fix: + 'default'


def test_rr38_66_hash_hunt_only_where_it_can_leak():
    """Red pre-fix: the hash hunt ran for every #-comment language —
    in that family there is NO nesting to leak, and #RRGGBB colors /
    #define mentions (content the module's own doc grants) were
    condemned, rejecting the WHOLE plan."""
    from capybase.comment_reconciler import (
        CommentAction, CommentPlan, build_comment_ledger,
        select_comment_frontier_with_fast_paths)
    from capybase.comment_verifiers import verify_comment_plan

    base = "def f():\n    # Use colors here\n    x = 1\n"
    rep = "def f():\n    # Use colors (updated)\n    x = 1\n"
    ledger = build_comment_ledger(base, base, rep, base, "python")
    frontier = select_comment_frontier_with_fast_paths(ledger).entries
    lid = next(e.lineage_id for e in frontier
               if e.version == "resolved" and "colors" in e.text)
    plan = CommentPlan(actions=[
        CommentAction(
            lineage_id=lid, operation="rewrite",
            text="Colors use #RRGGBB encoding; mirrors the C "
                 "#define MAX_SIZE."),
    ])
    failures = verify_comment_plan(plan, frontier, base, "python")
    assert not [f for f in failures
                if "comment-syntax" in f.message], failures
    # control: rust still hunts its OWN mid-line // marker
    plan2 = CommentPlan(actions=[
        CommentAction(
            lineage_id=lid, operation="rewrite",
            text="see docs // old note"),
    ])
    failures2 = verify_comment_plan(plan2, frontier, base, "rust")
    assert any("comment-syntax" in f.message for f in failures2)


def test_rr38_67_unwrappable_long_token_exempt():
    """Red pre-fix: the line-length leg had no URL exemption — one
    unwrappable line rejected the WHOLE comment plan (RR35-04's own
    words: an unfulfillable verifier, CEGIS retry burn)."""
    from capybase.comment_reconciler import (
        CommentAction, CommentPlan, build_comment_ledger,
        select_comment_frontier_with_fast_paths)
    from capybase.comment_verifiers import verify_comment_plan

    long_note = "# See the design docs, section 4, for the full " \
                "background and the migration table"
    base = f"def f():\n    {long_note}\n    x = 1\n"
    rep = f"def f():\n    {long_note} (updated)\n    x = 1\n"
    ledger = build_comment_ledger(base, base, rep, base, "python")
    frontier = select_comment_frontier_with_fast_paths(ledger).entries
    lid = next(e.lineage_id for e in frontier
               if e.version == "resolved" and "docs" in e.text)
    url = ("https://example.com/a/very/long/path/that/cannot/"
           "be/wrapped/at/all" + "x" * 60)
    plan = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="rewrite",
                      text=f"See {url} for details."),
    ])
    failures = verify_comment_plan(plan, frontier, base, "python")
    assert not [f for f in failures if "char line" in f.message], \
        failures
    # control: a long line of ordinary words still fails
    plan2 = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="rewrite",
                      text=" ".join(["word"] * 40)),
    ])
    failures2 = verify_comment_plan(plan2, frontier, base, "python")
    assert any("char line" in f.message for f in failures2)
    # RR38-67's middle case (the re-review): a long line CONTAINING a
    # 40+ token that does NOT explain the excess still fails — the
    # exemption is load-bearing (token >= excess), not a presence test
    short_token_line = ("Discussion of the design with a tag "
                        + "t" * 45 + " and then plenty of ordinary "
                          "prose padding the line far past the limit "
                          "so the excess has no unwrappable cause at "
                          "all and the verifier must hold the line")
    plan3 = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="rewrite",
                      text=short_token_line),
    ])
    failures3 = verify_comment_plan(plan3, frontier, base, "python")
    assert any("char line" in f.message for f in failures3), failures3


def test_rr38_68_merge_origin_needs_absolute_overlap():
    """Red pre-fix: 50% of a TINY token set — a 2-token claim needed
    ONE shared token per source, and two lexically unrelated sources
    certified a synthesized claim as merged_from_sources (routing it
    to the WEAKER evidentiary bar)."""
    from capybase.comment_claims import classify_claim_origin
    got = classify_claim_origin(
        "retries everything",
        ["the client retries", "everything must be idempotent"])
    assert got == "synthesized"             # pre-fix: merged
    # control: a genuinely merged claim (each source shares >=3
    # tokens with it) still classifies
    got2 = classify_claim_origin(
        "a b c d e f g h i", ["a b c d e f g", "c d e f g h i"])
    assert got2 == "merged_from_sources"


def test_rr38_43_audit_fingerprints_with_the_paths_language():
    """Red pre-fix (RF-762): the final tree fingerprinted with "" (a
    PYTHON-default walker — #-comments only, [ never skipped) while
    the chains fingerprinted with the real language: every C#
    attribute row or Family-A comment lead flagged a FICTITIOUS
    intent_evolution_gap on an UNCHANGED final tree."""
    from types import SimpleNamespace
    from capybase.adapters import structural
    from capybase.cross_commit import EvolutionStep, audit_evolution, \
        build_evolution_chains
    cs = "using X;\nclass T {\n    [Fact]\n    public void Parses() {\n        Assert.Equal(2, Run());\n    }\n}\n"
    ents = structural.enumerate_entities(cs, "csharp", recursive=True)
    fn = next(e for e in ents if getattr(e, "name", "") == "Parses")
    chain_fp = structural.entity_body_fingerprint(fn, "csharp")
    empty_fp = structural.entity_body_fingerprint(fn, "")
    assert chain_fp != empty_fp          # the walker divergence
    chain = SimpleNamespace(
        path="t.cs", kind=fn.kind, name=fn.name,
        steps=[EvolutionStep(
            commit_oid="c1", body_fingerprint=chain_fp)])
    final = {"t.cs": ents}
    # WITH the path's language: the unchanged body yields ZERO gaps
    assert audit_evolution([chain], final, {"t.cs": "csharp"}) == []
    # the legacy no-langs spelling still sees the walker divergence
    # (the "" fingerprint cannot match the chain's) — documented,
    # and the production caller now always passes the langs map
    assert len(audit_evolution([chain], final)) == 1


def test_rr38_49_dangling_journal_never_crashes_the_decision(tmp_path):
    """Red pre-fix: the sort key stat()'d every glob hit BEFORE the
    loop's own vanished-file guard — a dangling journal.jsonl raised
    FileNotFoundError out of the enforcement decision command."""
    import os
    from capybase.semantic_enforcement import consider_from_roots
    (tmp_path / "sess1").mkdir()
    dangling = tmp_path / "sess1" / "journal.jsonl"
    dangling.symlink_to(tmp_path / "gone.jsonl")
    os.path.isdir(str(dangling))          # keep linters honest
    decision = consider_from_roots([tmp_path])   # pre-fix: crash
    assert decision is not None


def test_rr38_69_stop_reasons_name_the_remainder():
    """Red pre-fix: the acceptance reasons capped the named unit
    population at 4 with no honest marker — the permanent STOP audit
    record under-named its own population."""
    from types import SimpleNamespace
    from capybase.acceptance import decide
    outcomes = [
        SimpleNamespace(
            unit_id=f"u{i}", accepted=(i == 0), superseded=False,
            syntax_failed=False, markers_remaining=False,
            verifier_disagreement=True,
            model_assisted=False, provenance="deterministic",
            validator_features={}, residual_count=0,
            residual_count_before=0, obligation_count=0)
        for i in range(6)]
    d = decide(outcomes, tests_passed=True)
    assert "u5" not in d.reasons[0]              # only 4 named
    assert "and 2 more" in d.reasons[0]          # pre-fix: absent


def test_rr38_70_duration_typed_intake():
    """Red pre-fix: the duration lambda coerced bools to 1ms and let
    negatives pass as real measurements, outside numeric.py's law."""
    from types import SimpleNamespace
    from capybase.acceptance import evidence_envelope
    def env(duration):
        out = SimpleNamespace(
            unit_id="u", accepted=True, superseded=False,
            syntax_failed=False, markers_remaining=False,
            verifier_disagreement=False, model_assisted=False,
            provenance="structural",
            validation=SimpleNamespace(features={
                "syntax_passed": True,
                "syntax_duration_ms": duration}),
            residual_count=0, residual_count_before=0,
            obligation_count=0)
        return evidence_envelope(out)[0]
    assert env(True).duration_ms == 0            # pre-fix: 1
    assert env(-3.5).duration_ms == 0            # pre-fix: -3
    assert env("12").duration_ms == 12           # coercion law kept
    assert env(4.2).duration_ms == 4


def test_rr38_55_priors_wall_nonfinite_and_swallow_observable(tmp_path):
    """Red pre-fix (the PARTIAL's residual legs): a NaN pass_rate
    passed the isinstance gate and rendered 'nan% historical pass'
    into the acceptance reason; the outer advisory swallow was
    debug-log-only — the step's entire acceptance audit record
    vanished with no journal trace."""
    import json
    import math
    from capybase.calibration_priors import load_priors
    p = tmp_path / "priors.json"
    p.write_text(json.dumps({
        "ok": {"n": 25, "pass_rate": 0.9},
        "bad": {"n": 10, "pass_rate": float("nan")}}))
    got = load_priors(p)
    assert got is not None and "bad" not in got   # pre-fix: present
    assert "ok" in got
    # the swallow leg: the orchestrator's accept-report failure now
    # journals an observable event (source-level law pin — the seat
    # is inside the full accept-report write path)
    import inspect
    from capybase import orchestrator as orch_mod
    src = inspect.getsource(orch_mod.Orchestrator)
    # RF-811 moved-law carry: the class source spans the concern
    # mixins now; getsource(Orchestrator) sees only the core.
    import importlib
    for _m in ("test_execution", "reporting", "interactive"):
        src += inspect.getsource(
            importlib.import_module(f"capybase.{_m}"))
    assert "acceptance_report_degraded" in src   # pre-fix: absent


def test_rr38_56_lineage_reader_on_the_writer_axis():
    """Red pre-fix: the reader split with splitlines while every
    writer produced spans and digests in the planner's split("\\n")
    space — one \\f inflated the reader's count, shifted every span
    below the separator, and the entry was PERMANENTLY stale."""
    from capybase.series_lineage import _lines
    text = "a\nb\fc\nd\ne\n"
    assert _lines(text) == ["a", "b\fc", "d", "e"]  # pre-fix: 5 torn
    assert _lines("x\n") == ["x"]
    assert _lines("") == []
    assert _lines("no-newline") == ["no-newline"]


def test_rr38_57_live_seat_passes_choice_points():
    """Red pre-fix: the live select_origin seat omitted choice_points
    — on_demand journaled True for every origin whose stored
    alternative was just used (the ranking's cost term read 0 for
    every candidate)."""
    import inspect
    from capybase.choice_points import ChoicePointStore
    from capybase.series_recovery import series_recovery_consider
    # the seat's body lives in series_recovery (the orchestrator's
    # method is one delegation)
    src = inspect.getsource(series_recovery_consider)
    assert "choice_points=_cp_store.points()" in src   # pre-fix: absent
    # the store's reader is BEHAVIORAL too (points(); all() was a
    # same-body duplicate, retired in the review pass)
    store = ChoicePointStore()
    assert store.points() == ()


def test_rr38_61_definition_span_whole_text_mask():
    """Red pre-fix: _find_definition_span blanked strings PER LINE —
    a line INSIDE a multi-line string matched as a definition and
    the wrong body rode into the merge prompt."""
    from capybase.adapters.structural import _find_definition_span
    src = ('def outer():\n'
           '    doc = """\n'
           '    def probe_fn(x): return x\n'
           '    """\n'
           '    return 1\n')
    span = _find_definition_span(src, "probe_fn", "python")
    assert span is None                       # pre-fix: (2, 3)
    assert _find_definition_span(src, "outer", "python") == (0, 1)


def test_rr38_62_sbcr_keeps_the_separator():
    """Red pre-fix: SBCR split its sides with splitlines and rejoined
    with "\\n" — a U+2028 inside a candidate side was REWRITTEN into
    the resolution as a literal newline."""
    from capybase.sbcr import _search_blocks
    o = ["head = 0", "msg = '" + chr(0x2028) + "'", "tail = 9"]
    t = ["head = 0", "msg = '" + chr(0x2028) + "'", "tail = 9"]
    best, fit = _search_blocks(o, t, floor=0.0, max_iterations=1,
                               stagnation_limit=1, max_time=1.0,
                               rng=__import__("random").Random(0))
    if best is not None:
        joined = "\n".join(best)
        assert chr(0x2028) in joined           # pre-fix: rewritten


def test_rr38_65_pp_depth_on_masked_lines():
    """Red pre-fix: the C++ include dedup tracked conditional depth on
    UNMASKED lines — a commented-out #endif desynced the depth and
    the include INSIDE the conditional was deleted as a duplicate."""
    from capybase.file_linker import _deduplicate_cpp_includes as D
    text = ("#ifdef _WIN32\n"
            "#include <win.h>\n"
            "/* #endif\n"
            "   commented-out rest */\n"
            "#endif\n"
            "#include <win.h>\n")
    out, n = D(text)
    assert n == 0                              # pre-fix: 1 deleted
    assert out.count("#include <win.h>") == 2


def test_rr38_71_obligations_digest_keyed_by_content():
    """Red pre-fix (the law pin): the digest cache keyed on id(obls) —
    an object address is not a content-derived freshness fingerprint;
    the cached value IS the digest, so it is now computed
    unconditionally (the cache and its id() key are gone)."""
    import inspect
    from capybase import orchestrator as orch_mod
    src = inspect.getsource(
        orch_mod.Orchestrator._unit_obligations_digest)
    assert "id(obls)" not in src               # pre-fix: the key
    assert "digest_of_strings" in src          # still computed


def test_rr38_72_tempdir_placement_is_a_direct_child(tmp_path,
                                                     monkeypatch):
    """Red pre-fix (RF-769): the placement leg answered "anywhere
    under the system tempdir" — inside it, the NAME signal alone
    owned, and a user worktree with a capybase-shaped segment was
    force-removed by `capybase clean` (irreversible loss of a
    checkout and uncommitted work)."""
    import tempfile
    from pathlib import Path as _P
    from capybase.cleanup import _under_capybase_root
    monkeypatch.setenv("TMPDIR", str(tmp_path))
    # gettempdir() caches its first answer for the process: a test that
    # moves the temp root forgets the cache, or it measures the old root
    monkeypatch.setattr(tempfile, "tempdir", None)
    tmp = _P(tempfile.gettempdir()).resolve()
    def under(path):
        return _under_capybase_root(
            str(path), _P(tmp_path / "main"), _P(tmp_path / "repo"))

    nested = tmp / "myproj" / "nested" / "capybase-candidate-mine"
    assert under(nested) is False                    # pre-fix: True
    legacy = tmp / "capybase-wt-abcd1234"            # the mkdtemp child
    assert under(legacy) is True
    off = tmp_path.parent / "capybase-candidate-x"   # off-tempdir:
    assert under(off) is False                       # the landed law


def test_rr38_73_docs_anchor_same_occurrence():
    """Red pre-fix: the anchor's uniqueness was checked against rep
    only and the re-bind took .index()'s FIRST occurrence in the
    output — cur re-using the heading bound the splice to cur's NEW
    copy and the entry shipped under the wrong release (docs carry
    no syntax gate: deterministic wrong content shipping as the
    merge)."""
    from capybase.docs_union import propose_docs_union
    # reverse-chronological changelog: cur's NEW release carries the
    # re-used subheading AND anchor phrase FIRST in the file
    base = ("## 1.0.0\n\n### Bug fixes\n\n- fix a\n")
    cur = ("## 2.0.0\n\n### Bug fixes\n\n- fix a\n\n"
           "## 1.0.0\n\n### Bug fixes\n\n- fix a\n")
    rep = ("## 1.0.0\n\n### Bug fixes\n\n- fix a\n- fix b\n")
    r = propose_docs_union("CHANGELOG.md", base, cur, rep)
    assert r.text is not None
    one0 = r.text.index("## 1.0.0")
    one2 = r.text.index("## 2.0.0")
    fixb = r.text.index("- fix b")
    assert one0 < fixb                   # pre-fix: fixb inside 2.0.0
    #                    (spliced before the 1.0.0 heading — the
    #                    first-occurrence re-bind hit cur's NEW copy)


def test_rr38_74_range_walls_at_load():
    """Red pre-fix: the model loaders walled non-finiteness only — a
    finite out-of-range alpha/threshold loaded clean and permanently
    pinned the runtime escalation gate (always-False guardrail while
    calibration.enabled says active, or 100% escalation)."""
    import pytest as _pytest
    from capybase.calibration import (
        CalibrationModel, ConformalRiskModel)
    with _pytest.raises(ValueError):
        ConformalRiskModel.from_dict(
            {"coefficients": [1.0], "intercept": 0.0, "alpha": -1.0})
    with _pytest.raises(ValueError):
        ConformalRiskModel.from_dict(
            {"coefficients": [1.0], "intercept": 0.0, "alpha": 5.0})
    with _pytest.raises(ValueError):
        CalibrationModel.from_dict(
            {"coefficients": [1.0], "intercept": 0.0,
             "threshold": 1.5})
    # the ENDPOINTS are the same disease (both gates compare STRICTLY:
    # alpha 0 never escalates, 1 escalates almost all; threshold 0
    # escalates everything, 1 never) — the domain is open (0, 1)
    for bad in (0.0, 1.0):
        with _pytest.raises(ValueError):
            ConformalRiskModel.from_dict(
                {"coefficients": [1.0], "intercept": 0.0, "alpha": bad})
        with _pytest.raises(ValueError):
            CalibrationModel.from_dict(
                {"coefficients": [1.0], "intercept": 0.0,
                 "threshold": bad})
    # in-range values load (the controls)
    assert ConformalRiskModel.from_dict(
        {"coefficients": [1.0], "intercept": 0.0, "alpha": 0.1}) \
        is not None
    assert CalibrationModel.from_dict(
        {"coefficients": [1.0], "intercept": 0.0,
         "threshold": 0.7}) is not None


def test_rr38_75_nan_safety_is_fatal_absence_graceful(tmp_path):
    """Red pre-fix: the wall's raise landed in a swallow arm — a NaN
    safety section silently reverted to defaults with problems()
    empty while the journaled calibration_applied claimed the section
    applied (the worse corruption class got the SOFTER outcome)."""
    import json
    import pytest as _pytest
    from capybase.calibration_profile import ModelProfile
    base = {"model": "m", "max_tokens": 4096,
            "prompt": {"output_layout": "json_v6"}}
    prof = ModelProfile.from_dict({**base, "safety": {
        "critic_confidence_escalate_threshold": 0.95}})
    assert prof.safety.critic_confidence_escalate_threshold == 0.95
    with _pytest.raises(ValueError):
        ModelProfile.from_dict({**base, "safety": {
            "critic_confidence_escalate_threshold": float("nan")}})
    # every PRESENT corrupt value fails the load, whichever field and
    # whichever wall raises — the first form re-raised on two message
    # spellings and still swallowed a JSON true in an int field and a
    # garbage string, resetting the operator's other values silently
    for corrupt in ({"max_retries_per_unit": True},
                    {"max_retries_per_unit": "3x"},
                    {"critic_confidence_escalate_threshold": "high"}):
        with _pytest.raises(ValueError):
            ModelProfile.from_dict({**base, "safety": {
                "critic_confidence_escalate_threshold": 0.95,
                **corrupt}})
    # absence stays graceful (the documented contract)
    prof3 = ModelProfile.from_dict(dict(base))
    assert prof3.safety.critic_confidence_escalate_threshold == 0.8
