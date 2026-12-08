"""S28-54: sibling-signature injection — the weave-band repair lever.

The duckdb weave band fails 1-2 compile errors from passing; 5/8 of the
error identifiers have declaration-shaped lines findable in a conflict
side (S28-54 census). The diagnostic vectors below are the s28 harvest's,
verbatim; the side lines are synthetic stand-ins carrying the same
declaration/usage shapes the testdata sides had, under an invented
codebase's identifiers. The injection is a candidate generator: the
guards decline (never guess), the whole-file gate decides.
"""

from __future__ import annotations

from capybase.conflict_model import VerificationFailure
from capybase.orchestrator import _try_signature_injection
from capybase.signature_repair import (
    extract_signature_gaps,
    find_declaration_lines,
    inject_declaration,
)

# --- live harvest vectors (S28-54) -----------------------------------------

_0125 = ("../../../src/main/parse_iterator.cpp:155:17: error: "
         "\u2018parser_cache\u2019 was not declared in this scope; "
         "did you mean \u2018ParserCache\u2019?")
_0126 = ("../../../src/parser/parser.cpp:375:9: error: "
         "\u2018cache\u2019 was not declared in this scope")
_0129 = ("error: \u2018class duckdb::TokenizerBehavior\u2019 has no member "
         "named \u2018keyword_helper\u2019")

# Side-line stand-ins for the duckdb-history-0125..0128 testdata sides:
# the shapes the census met (a call-initialised reference, a bare
# `Type name;`, usage-only lines), not corpus text. `cache` keeps its
# name because the 0126 diagnostic above reports it.
_0125_CURRENT = (
    "\tauto &sink_store = Station::Open(station_ctx).GetSinkStore();\n"
    "\tsink_store.GetCodec().DecodeFrames(frame_opts);\n"
)
_0126_CURRENT = (
    "\tSinkStore &cache = station.FetchSink();\n"
    "\tcache.Drain();\n"
    "\tSinkStore cache;\n"
)
_0126_REPLAYED = (
    "\tSinkStore &cache = station.FetchSink();\n"
    "\trule_table = cache.Drain();\n"
)


def test_extract_undeclared_identifiers_with_lines():
    gaps = extract_signature_gaps([_0125, _0126, _0129])
    assert ("parser_cache", 155) in gaps
    assert ("cache", 375) in gaps
    assert ("keyword_helper", None) in gaps
    assert extract_signature_gaps([_0126])
    assert not extract_signature_gaps(
        ["no matching function for call to f()"])


def test_declaration_shape_accepts_real_side_lines_and_rejects_usages():
    # census hits — all findable
    assert find_declaration_lines([_0125_CURRENT], "sink_store") == [
        "auto &sink_store = Station::Open(station_ctx)"
        ".GetSinkStore();"]
    # self-contained-first ordering (S28-82): `SinkStore cache;` (no
    # call) precedes the context-dependent call-initialised reference
    assert find_declaration_lines(
        [_0126_CURRENT, _0126_REPLAYED], "cache")[0] == "SinkStore cache;"
    assert find_declaration_lines(
        ["\tSinkStore cache;\n\tcache.GetCodec().DecodeFrames(b);"],
        "cache") == ["SinkStore cache;"]
    assert find_declaration_lines(
        ["\tSampleCodec codec(frame_opts, rule_table.GetChecksums());"],
        "codec") == ["SampleCodec codec(frame_opts, "
                     "rule_table.GetChecksums());"]
    # census misses — usage-only shapes must NOT count as declarations
    assert find_declaration_lines(
        ["\trule_table = cache.Drain();"], "cache") == []
    assert find_declaration_lines(
        ["\tsink_store.GetCodec().DecodeFrames(frame_opts);"],
        "sink_store") == []
    assert find_declaration_lines(
        ["\tcursor = codec.checksum_table.IsKnown(w) ? a : b;"],
        "checksum_table") == []
    # absent from both sides -> decline (the license's direction 2)
    assert find_declaration_lines([_0126_REPLAYED], "codec") == []


def test_injection_inserts_before_reported_usage_reindented():
    buffer = (
        "void step() {\n"
        "\tif (ready) {\n"
        "\t\tconsume(cache);\n"          # line 3 — the reported usage
        "\t}\n"
        "}\n"
    )
    out = inject_declaration(buffer, "cache", 3, "SinkStore cache;")
    assert out is not None
    lines = out.splitlines()
    assert lines[2] == "\t\tSinkStore cache;"     # re-indented to usage
    assert lines[3] == "\t\tconsume(cache);"
    assert lines[2].endswith(";") and "SinkStore" in lines[2]


def test_injection_declines_when_identifier_already_in_resolution():
    # the license's direction 1: present-in-resolution -> NO injection
    buffer = (
        "void step() {\n"
        "\tSinkStore cache;\n"
        "\tconsume(cache);\n"
        "}\n"
    )
    assert inject_declaration(buffer, "cache", 3, "SinkStore cache;") is None


def test_injection_declines_when_usage_line_unlocatable():
    assert inject_declaration(
        "void step() {\n\tconsume(other);\n}\n",
        "cache", 2, "SinkStore cache;") is None
    assert inject_declaration(
        "void step() {\n\tconsume(cache);\n}\n",
        "cache", 99, "SinkStore cache;") is not None  # fallback finds it
    assert inject_declaration(
        "void step() {\n\tconsume(other);\n}\n",
        "cache", None, "SinkStore cache;") is None


def _fail(msg: str) -> VerificationFailure:
    return VerificationFailure(validator="syntax", severity="error",
                               message=msg)


def test_orchestrator_helper_end_to_end_and_decline_paths():
    buffer = (
        "void step() {\n"
        "\tif (ready) {\n"
        "\t\tconsume(cache);\n"
        "\t}\n"
        "}\n"
    )
    # happy: the 0126-shaped failure + a side carrying the declaration —
    # the self-contained variant is tried first (S28-82)
    out, applied = _try_signature_injection(
        buffer, [_fail(_0126)], [_0126_CURRENT, _0126_REPLAYED])
    assert out is not None and "SinkStore cache;" in out
    assert applied == [("cache", "SinkStore cache;")]
    # decline: identifier absent from both sides (direction 2)
    out2, applied2 = _try_signature_injection(
        buffer, [_fail(_0126)], ["\tint unrelated;\n"])
    assert out2 is None and applied2 == []
    # decline: identifier already declared NEAR the usage (the scope-local
    # present-in-resolution guard; the reported line matches this buffer)
    declared = buffer.replace("consume(cache);", "SinkStore cache;\n\tconsume(cache);")
    declared_fail = _fail(
        "parser.cpp:4:9: error: \u2018cache\u2019 was not declared in this scope")
    out3, _ = _try_signature_injection(
        declared, [declared_fail], [_0126_CURRENT])
    assert out3 is None
    # decline: failures carry no signature-gap shape at all
    out4, _ = _try_signature_injection(
        buffer, [_fail("error: expected ',' or '...' before '}' token")],
        [_0126_CURRENT])
    assert out4 is None


def test_gate_declined_pairs_are_memoized():
    """S28-74: a (identifier, declaration) pair the whole-file gate already
    declined must not re-fire on later loop iterations — each unmemoized
    retry re-derives the identical decline and burns a full build probe
    (observed on duckdb-0125/0126/0127)."""
    buffer = (
        "void step() {\n"
        "\tif (ready) {\n"
        "\t\tconsume(cache);\n"
        "\t}\n"
        "}\n"
    )
    out, applied = _try_signature_injection(
        buffer, [_fail(_0126)], [_0126_CURRENT])
    assert out is not None and applied
    # the same call with BOTH variants memoized declines without
    # re-injecting; declining the self-contained variant falls through to
    # the context-dependent one (S28-82 ordering: self-contained first)
    out2, applied2 = _try_signature_injection(
        buffer, [_fail(_0126)], [_0126_CURRENT],
        declined={("cache", "SinkStore cache;")})
    assert out2 is not None and applied2 == [
        ("cache", "SinkStore &cache = station.FetchSink();")]
    out3, applied3 = _try_signature_injection(
        buffer, [_fail(_0126)], [_0126_CURRENT],
        declined={("cache", "SinkStore &cache = station.FetchSink();"),
                  ("cache", "SinkStore cache;")})
    assert out3 is None and applied3 == []


def test_declaration_variants_self_contained_first():
    """S28-82: find_declaration_lines returns ALL variants, self-contained
    (no call) first — the 0126 sides carry both a bare `Type name;` and
    a call-initialised reference (the `_0126_*` stand-ins), and only the
    self-contained one can compile at an arbitrary usage site."""
    from capybase.signature_repair import find_declaration_lines
    variants = find_declaration_lines(
        [_0126_CURRENT, _0126_REPLAYED], "cache")
    assert variants == [
        "SinkStore cache;",
        "SinkStore &cache = station.FetchSink();",
    ]
    # dedup: the shared declaration appears once even though both sides
    # carry it
    assert len([v for v in variants if "FetchSink" in v]) == 1


def test_declined_first_variant_falls_through_to_the_next():
    """The gate declined the self-contained variant in an earlier loop
    iteration — the next attempt must try the SECOND variant rather than
    skipping the identifier entirely."""
    buffer = (
        "void step() {\n"
        "\tif (ready) {\n"
        "\t\tconsume(cache);\n"
        "\t}\n"
        "}\n"
    )
    declined = {("cache", "SinkStore cache;")}
    out, applied = _try_signature_injection(
        buffer, [_fail(_0126)], [_0126_CURRENT], declined=declined)
    assert out is not None
    # ...but this side has no second variant, so a declined single-variant
    # identifier still declines:
    out2, applied2 = _try_signature_injection(
        buffer, [_fail(_0126)], ["\tSinkStore cache;\n"], declined=declined)
    assert out2 is None and applied2 == []


def test_declaration_guard_is_scope_local_not_file_global():
    """S28-82: a declaration in an UNRELATED earlier function must not
    decline the injection — gcc's not-declared error is scope-specific
    (duckdb-0126's blocker: the call-initialised reference to `cache`
    at ~line 30 shadowed the guard while the usage at 375 sat in a
    different scope).
    Only a declaration NEAR the usage (the same local scope, plausibly)
    declines."""
    far_decl = "\n".join(
        ["SinkStore &cache = station.FetchSink();"] + ["int pad%d = 0;" % i for i in range(60)]
    )
    buffer = (
        "void other() {\n"
        + far_decl
        + "\n}\n\n"
        + "void step() {\n"
        + "\tif (ready) {\n"
        + "\t\tconsume(cache);\n"
        + "\t}\n"
        + "}\n"
    )
    out = inject_declaration(buffer, "cache", None, "SinkStore cache;")
    assert out is not None, (
        "a declaration 60+ lines away is in a different scope — the "
        "injection must be allowed")
    # a declaration immediately before the usage still declines
    near = (
        "void step() {\n"
        "\tSinkStore cache;\n"
        "\tconsume(cache);\n"
        "}\n"
    )
    assert inject_declaration(near, "cache", 3, "SinkStore cache;") is None


def test_decline_memo_resets_per_step(repo, monkeypatch):
    """S28-85: the decline memo must not survive across rebase steps — a
    declined pair is a fact about one step's buffer/sides; the same path
    at a later step has a new buffer and the arm must engage again.
    Drives _resolve_step's step-start reset via the empty-gather early
    return."""
    from capybase.config import Config
    from capybase.orchestrator import Orchestrator, StepResult
    from capybase.resolution_engine import ResolutionEngine

    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=ResolutionEngine(cfg.model),
        out=lambda *_a, **_k: None,
    )
    # a prior step left a decline memo behind
    orch._sig_declined_gate = {"f.cpp": {("cache", "SinkStore cache;")}}
    monkeypatch.setattr(
        orch, "_gather_step",
        lambda: StepResult(step_index=0, escalated=False,
                           units_by_path={}))
    result = orch._resolve_step()
    assert getattr(orch, "_sig_declined_gate", {}) == {}, (
        "the decline memo must reset at each step start — a stale memo "
        "would suppress the injection arm for the same path at later "
        "steps")


def test_rr_n55_control_flow_statements_are_not_declarations():
    """RR-N-55: the old _DECL_TYPO matched 'return ' as a "type"
    prefix — 'return foo;' classified as a declaration of foo
    (self-contained, FRONT of the candidates), so the repair
    injected a bogus early-return before the usage; 'throw'/'delete'
    likewise; and a bare 'return foo;' inside the present-in-scope
    window falsely declined the genuine declaration."""
    # leg 1: the keyword statement precedes the real declaration in
    # the sides — the REAL one must win (pre-fix: 'return foo;')
    sides = ["void a() {\n    return foo;\n}\n\nSinkStore foo;\n"]
    assert find_declaration_lines(sides, "foo") == ["SinkStore foo;"]
    assert find_declaration_lines(
        ["throw err;\nError err;"], "err") == ["Error err;"]
    assert find_declaration_lines(
        ["delete ptr;\nBuffer ptr;"], "ptr") == ["Buffer ptr;"]
    # leg 2: a bare 'return foo;' within the local window before the
    # usage is NOT an in-scope declaration — the injection proceeds
    # (pre-fix: declined None)
    buf = "\n".join(["void step() {"]
                    + ["    filler_%d();" % i for i in range(10)]
                    + ["    return foo;"]
                    + ["    filler2_%d();" % i for i in range(10)]
                    + ["    consume(foo);"]) + "\n"
    out = inject_declaration(buf, "foo", reported_line=22,
                             decl_line="SinkStore foo;")
    assert out is not None, "the earlier bare return must not decline"
    assert "SinkStore foo;" in out
    # controls: real declarations still found, usage lines still not
    assert find_declaration_lines(
        ["\tSinkStore cache;\n\tcache.Use();"], "cache") == ["SinkStore cache;"]


def test_rr13_12_comment_tolerant_and_else_reserved():
    """RR13-12 (fails pre-fix): the semicolon test ran on the RAW line
    — a declaration with a trailing comment (FrameCursor cursor; //
    note) was rejected, and the present-in-scope guard missed existing
    commented declarations (duplicate injections). And the reserved
    keyword set lacked the control-flow heads the typo class could
    impersonate — 'else foo = 1;' classified as a declaration of foo.
    The semicolon is judged on the comment-stripped code; the reserved
    set covers else/if/for/while/switch/break/continue/typedef/
    default."""
    from capybase.signature_repair import find_declaration_lines as F
    assert F(["FrameCursor cursor; // local\n"], "cursor") == [
        "FrameCursor cursor; // local"]
    assert F(["FrameCursor cursor;\n"], "cursor") == ["FrameCursor cursor;"]
    for kw in ("else", "if", "while", "switch", "typedef"):
        assert F([f"{kw} foo = 1;\n"], "foo") == [], kw


def test_rr16_05_gaps_are_attributed_to_their_own_file():
    """RR16-05: _LOCATION_RE discarded the diagnostic's PATH — in a
    multi-file build, an include/ header diagnostic's gap was injected
    into whatever src/ file was under repair (probe pre-fix: the hpp
    gap ('ParserCache', 50) rode beside the cpp gap). The path is
    captured now and extract_signature_gaps filters by the repair
    target's basename suffix; locationless messages pass through."""
    from capybase.signature_repair import extract_signature_gaps

    msgs = [
        "include/parser.hpp:50:10: error: 'ParserCache' was not declared in this scope",
        "src/parser.cpp:120:5: error: 'Token' was not declared in this scope",
    ]
    assert extract_signature_gaps(msgs) == \
        [("ParserCache", 50), ("Token", 120)]  # unfiltered default
    assert extract_signature_gaps(msgs, "src/parser.cpp") == \
        [("Token", 120)]
    assert extract_signature_gaps(msgs, "include/parser.hpp") == \
        [("ParserCache", 50)]
    # repo-relative diagnostic paths match by basename suffix
    assert extract_signature_gaps(
        ["../../src/parser.cpp:9:1: error: 'T' was not declared in this scope"],
        "src/parser.cpp") == [("T", 9)]
    # locationless messages carry no file — they pass through
    assert extract_signature_gaps(
        ["error: 'X' was not declared in this scope"], "src/parser.cpp") == \
        [("X", None)]


def test_rr21_06_suffix_named_translation_units_do_not_pollute():
    """RR21-06 (fails pre-fix): the target filter used an UNANCHORED
    suffix compare — 'src/audio_engine.cpp'.endswith('engine.cpp')
    is True — so diagnostics from every similarly-suffixed
    translation unit (audio_engine, mock_engine, string_util vs
    util) were attributed to the file under repair, and the repair
    loop injected FOREIGN declarations into it (live-probed
    pre-fix: gaps for src/engine.cpp carried sample_rate@42 and
    stub@7 from OTHER files). Basename equality decides now."""
    from capybase.signature_repair import extract_signature_gaps
    msgs = [
        "src/engine.cpp:10:5: error: 'widget' was not declared in this scope",
        "src/audio_engine.cpp:42:15: error: 'sample_rate' was not declared in this scope",
        "tests/mock_engine.cpp:7:3: error: 'stub' was not declared in this scope",
    ]
    assert extract_signature_gaps(msgs, target_path="src/engine.cpp") == \
        [("widget", 10)]
    # the exact basename in another directory still matches (the
    # RR16-05 design: repo-relative or ../../-prefixed diagnostics)
    assert extract_signature_gaps(
        ["../build/engine.cpp:3:1: error: 'w' was not declared "
         "in this scope"],
        target_path="src/engine.cpp") == [("w", 3)]
    # no-location messages still pass through; empty target unfiltered
    assert extract_signature_gaps(
        ["error: 'orphan' was not declared in this scope"],
        target_path="src/engine.cpp") == [("orphan", None)]
    assert extract_signature_gaps(msgs, target_path="") is not None
    assert len(extract_signature_gaps(msgs, target_path="")) == 3
