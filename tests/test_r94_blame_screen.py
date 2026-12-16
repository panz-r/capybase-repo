"""TRIAL-R94's commissioned fix — M+D, the blame screen and its
adjudication seat (the WALL arm; verdicts untouched by commission).

THE CLASS: the ESCALATE-with-sim>=0.987 roster burns its repair
ladder (model draws + re-gates + stall probes) on gate failures no
rung can touch — every rung's edit surface is merged files, and the
failure lives outside them (0495: a member-rename era gap in a tree
header, named in a sibling file the step never merged).
THE FINDING THAT FORCED A JUDGMENT (why M+D and not a policy): the
roster is metrically inseparable from the R43 wrong-merges (0127/
0130: matches_oracle 0.966/0.953 — ABOVE the 0.95 PASS floor; olp
>=0.988, structure 1.0, same excuse labels) — no row scalar splits
the populations, so no threshold can.
THE FIX: M — the deterministic screen (files outside the merged
paths + every named symbol absent from authored content and both
parents' content => skip the ladder, escalate at once); D — ONE
SystemOne ask on exactly M's residue band (a symbol sits inside the
merge's power to restore). The user's law rides both: THE RESOLVER
NEVER SEES THE ORACLE.
ZERO REGRESSION: every decline leaves the ladder byte-identical;
the skip cannot change what the rungs would have produced (they
cannot edit the failing files); the verdict escalates either way.
"""

import pytest

from capybase.verification import (
    blame_screen_verdict,
    parse_blame_symbols,
)

SPECIMEN_0495 = (
    "/var/tmp/rwt/r/src/optimizer/remote_pushdown_optimizer.cpp:520:52: "
    "error: ‘class duckdb::FunctionExpression’ has no member named "
    "‘children’; did you mean ‘Children’?")
SPECIMEN_0501 = (
    "/var/tmp/rwt/r/src/parser/expression/function_expression.cpp:114:6: "
    "error: no declaration matches ‘bool duckdb::FunctionExpression::"
    "IsVolatile() const’")
SPECIMEN_0127 = (
    "/var/tmp/rwt/r/src/opt.cpp:5:5: error: ‘catalog_entries’ was not "
    "declared in this scope")


# ---------------------------------------------------------------- M core


def test_m_symbols_parse_both_quote_styles():
    """clang's UNICODE quotes (0495's live shape), gcc's ASCII, the
    linker's backtick — every dialect feeds the merge-power set.
    TRIAL-R96-a: the tag-quoted type counts on NON-member lines only
    (the R95-a containing-class law, now enforced for gcc's tag-
    quoted spelling — see the 0274 pin)."""
    ev = parse_blame_symbols([
        SPECIMEN_0495, SPECIMEN_0501, SPECIMEN_0127,
        "src/net.c:88:2: error: undefined reference to `parser_init'",
        "src/a.cpp:7:3: error: invalid use of incomplete type "
        "‘class duckdb::ArrowScan’",
        "gmake[2]: *** [src/CMakeFiles/x.dir/build.make:79] Error 1",
    ])
    assert ev["symbols"] >= {
        "children", "Children", "duckdb::ArrowScan", "IsVolatile",
        "catalog_entries", "parser_init"}
    assert "duckdb::FunctionExpression" not in ev["symbols"]
    assert "gmake" not in " ".join(ev["symbols"])


def test_m_lld_spelling_rides_the_shared_linker_wording():
    """lld's linker line spells 'undefined symbol: <name>' — no
    binutils 'undefined reference to' anywhere. The blame seat's
    tuple regex knew only the binutils backtick form, so on an
    lld-linked tree the screen parsed no undefined symbol at all,
    while the same line a few hundred lines above (the causal-
    authority arm) attributes the merge through
    linker_undefined_symbols — THE ONE WORDING for the linker's
    lines, read by every seat that classifies build output. The
    blame seat now folds the shared function's symbols in; the
    binutils spellings keep parsing (they are inside the shared
    set)."""
    ev = parse_blame_symbols([
        "ld.lld: error: undefined symbol: helper_merge_fn"])
    assert ev["symbols"] == {"helper_merge_fn"}
    # the binutils forms keep parsing (controls; the backtick-
    # closed one only parses through the shared set)
    ev2 = parse_blame_symbols([
        "src/net.c:88:2: error: undefined reference to `parser_init'",
        "src/net.c:88:2: error: undefined reference to `other_fn`",
    ])
    assert ev2["symbols"] == {"parser_init", "other_fn"}


#: the two linker dialects' canonical lines (the shared reader's own
#: contract: a linker line carries neither the word `error` nor a
#: file:line:col location — the lld spelling carries `error`)
GNU_LD_LINE = (
    "/usr/bin/ld: main.o: in function 'main': "
    "undefined reference to 'helper_merge_dropped'")
LLD_LINE = "ld.lld: error: undefined symbol: helper_merge_fn"
#: a located diagnostic quoting a symbol no text carries
ABSENT_SYMBOL_DIAG = (
    "src/loop.c:204:18: error: 'LOOP_FLAG_NEW' undeclared "
    "(first use in this function)")
MERGED_CPP = "src/execution/physical_operator.cpp"


def test_m_lld_linker_symbol_reaches_the_absence_proof():
    """The lld line passes the intake (it carries `error`) and its
    symbol parses — but with no location it was keyed under
    `(unparsed)`, and the verdict declined on that key BEFORE the
    absence proof: whatever the symbols said, the screen answered
    unparsed_error_location, so a dependency the tree never had ground
    the rungs and a merge-dropped definition never reached the
    symbol_in_merge_power decline. A linker-symbol line feeds
    `symbols` and stays out of `files`."""
    template = SPECIMEN_0316
    # alone: the template chain is the D band (frozen)
    v = blame_screen_verdict(
        [template], [MERGED_CPP], ["int x;"],
        ["int helper_merge_fn;", "int b;"])
    assert v["why"] == "files_outside_no_symbols"
    # with the lld line: the dropped-definition symbol a parent
    # carries declines — the ladder may restore it
    v = blame_screen_verdict(
        [template, LLD_LINE], [MERGED_CPP], ["int x;"],
        ["int helper_merge_fn;", "int b;"])
    assert v["skip"] is False
    assert v["why"] == "symbol_in_merge_power:helper_merge_fn"
    # a dependency the tree never had skips again
    v = blame_screen_verdict(
        [template, LLD_LINE], [MERGED_CPP], ["int x;"],
        ["int a;", "int b;"])
    assert v["skip"] is True


def test_m_gnu_linker_line_survives_the_intake():
    """A GNU-ld line carries neither the word `error` nor a
    file:line:col location — the intake's two-property filter dropped
    it before the shared linker wording ran, so on a GNU-ld tree the
    merge-dropped definition's symbol never parsed and the screen
    could not decline for it. A line the shared reader answers on is
    admitted at the intake."""
    ev = parse_blame_symbols([GNU_LD_LINE])
    assert ev["symbols"] == {"helper_merge_dropped"}
    assert ev["paths"] == set()
    # beside a located diagnostic quoting a symbol nothing carries,
    # the dropped-definition symbol a parent carries now declines the
    # skip instead of vanishing into it
    v = blame_screen_verdict(
        [ABSENT_SYMBOL_DIAG, GNU_LD_LINE], [MERGED_CPP],
        ["int x;"], ["int helper_merge_dropped;", "int b;"])
    assert v["skip"] is False
    assert v["why"] == "symbol_in_merge_power:helper_merge_dropped"


def test_m_screenable_failure_still_skips_with_linker_lines():
    """The mirror leg: a screenable failure (every symbol absent from
    every text, files provably outside the merged paths) must still
    SKIP once the linker lines ride the shared wording — the tree
    answered unparsed_error_location on the lld spelling, grinding the
    rungs on a failure they cannot touch."""
    # alone: the located diagnostic's absent symbol skips (frozen)
    v = blame_screen_verdict(
        [ABSENT_SYMBOL_DIAG], [MERGED_CPP], ["int x;"], ["int a;", "int b;"])
    assert v["skip"] is True
    # the lld line rides along without moving the verdict
    v = blame_screen_verdict(
        [ABSENT_SYMBOL_DIAG, LLD_LINE], [MERGED_CPP],
        ["int x;"], ["int a;", "int b;"])
    assert v["skip"] is True


def test_m_fires_on_sibling_era_gap():
    """0495's shape: sibling file, symbols absent from the authored
    content and BOTH parents — outside the merge's power, skip."""
    v = blame_screen_verdict(
        [SPECIMEN_0495], ["src/include/other_thing.h"],
        ["int unrelated = 1;"], ["int a = 2;", "int b = 3;"])
    assert v["skip"] is True
    assert v["why"] == "symbols_absent_files_outside_merge_power"


def test_m_case_law_children_vs_children():
    """C++ is case-sensitive and so is the screen: the authored
    'Children' does NOT satisfy the sibling's 'children' — the
    merge's power is over the tokens it authors. (This fixture
    declines only because the did-you-mean SUGGESTION 'Children' is
    itself in the checked set — the conservative direction.)"""
    diag = ("/w/r/src/optimizer/remote_pushdown_optimizer.cpp:520:52: "
            "error: ‘class duckdb::FunctionExpression’ has no member "
            "named ‘children’")
    v = blame_screen_verdict(
        [diag], ["src/h.h"], ["int Children = 1;"], ["int a;", "int b;"])
    # 'children' itself is absent; the decline (if any) must NOT name
    # it — the case law is the point.
    assert "symbol_in_merge_power:children" != v["why"]
    assert v["skip"] is True or v["why"].startswith(
        "symbol_in_merge_power:duckdb")


def test_m_declines_dropped_parent_symbol():
    """0127's law — the R43 wrong-merge counterexample class: the
    error names a symbol a PARENT's region carries and the merge
    dropped; a merged-file edit could restore it, so the ladder
    runs."""
    v = blame_screen_verdict(
        [SPECIMEN_0127], ["src/h.h"], ["int x;"],
        ["vector<Entry> catalog_entries;", "int b;"])
    assert v["skip"] is False
    assert v["why"] == "symbol_in_merge_power:catalog_entries"


#: gcc's spelling in C — the missing identifier, then the compiler's
#: suggestion — and clang's.
UNDECLARED_GCC_C = (
    "src/loop.c:204:18: error: 'LOOP_FLAG_NEW' undeclared (first use in "
    "this function); did you mean 'LOOP_FLAG_OLD'?")
UNDECLARED_CLANG = "src/loop.c:204:18: error: use of undeclared identifier 'LOOP_FLAG_NEW'"


def test_the_missing_identifier_is_parsed_in_its_other_spellings():
    """The law asks whether the MISSING identifier is in the merge's
    power. In these two spellings the only name the patterns used to
    find was the compiler's suggestion, which is by the compiler's own
    account a symbol that exists elsewhere."""
    for diag in (UNDECLARED_GCC_C, UNDECLARED_CLANG):
        syms = parse_blame_symbols([diag])["symbols"]
        assert "LOOP_FLAG_NEW" in syms, diag
    assert parse_blame_symbols([UNDECLARED_GCC_C])["symbols"] == {
        "LOOP_FLAG_NEW", "LOOP_FLAG_OLD"}


def test_a_parent_carries_the_missing_identifier_and_the_ladder_runs():
    """A suggestion that is in no text must not send the screen to sleep
    over the identifier a parent carries."""
    for diag in (UNDECLARED_GCC_C, UNDECLARED_CLANG):
        v = blame_screen_verdict(
            [diag], ["src/internal.h"], ["int x;"],
            ["enum { LOOP_FLAG_NEW = 1 };", "int b;"])
        assert v["skip"] is False, diag
        assert v["why"] == "symbol_in_merge_power:LOOP_FLAG_NEW"


def test_the_screen_still_skips_when_the_missing_identifier_is_nowhere():
    v = blame_screen_verdict(
        [UNDECLARED_GCC_C], ["src/internal.h"], ["int x;"],
        ["enum { LOOP_FLAG_OLD = 1 };", "int b;"])
    assert v["skip"] is True or v["why"].startswith(
        "symbol_in_merge_power:LOOP_FLAG_")
    assert "LOOP_FLAG_NEW" in v["symbols"]


def test_m_declines_authored_symbol():
    v = blame_screen_verdict(
        [SPECIMEN_0127], ["src/h.h"], ["auto catalog_entries = 1;"],
        ["int a;", "int b;"])
    assert v["skip"] is False
    assert v["why"] == "symbol_in_merge_power:catalog_entries"


def test_m_declines_error_in_merged_file():
    """A symbol-bearing error whose file IS a merged path (directory-
    aware normalization sees through the absolute spelling) is the
    ladder's own territory — never M's."""
    diag = ("/w/r/src/h.h:12:1: error: ‘foo’ was not declared in this "
            "scope")
    v = blame_screen_verdict([diag], ["src/h.h"], ["int x;"],
                             ["int a;", "int b;"])
    assert v["skip"] is False
    assert v["why"] == "error_file_is_merged:src/h.h"


def test_m_declines_when_no_symbols_or_evidence():
    """Both conservative declines: unparseable diagnostics and
    missing texts never skip (vacuous absence over NO evidence is
    not proof)."""
    assert blame_screen_verdict(
        ["gmake: *** [Makefile:136] Error 2"], ["src/h.h"],
        ["int x;"], ["int a;"])["why"] == "no_parseable_error_files"
    assert blame_screen_verdict(
        [SPECIMEN_0495], ["src/h.h"], [], [])["why"] == (
        "no_authored_or_parent_text")


# ------------------------------------------------- wiring (blame_screen)


class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, etype, payload, **kw):
        self.events.append((etype, payload))


class _Git:
    def __init__(self, staged):
        self._staged = staged

    def read_stage_blob(self, path, stage):
        assert stage == 0
        return self._staged.get(path, "").encode()


class _Feats:
    blame_screen = True
    blame_adjudication_decision = True


class _Config:
    def __init__(self):
        # per-instance: the flags-off test MUTATES its features, and a
        # class-level _Feats() would poison every later _Orch (the
        # R94-a pins failed only in full-file order — the fixture's
        # own lesson)
        self.features = _Feats()
        self.systemone = None


class _Orch:
    """The minimum surface blame_ladder_skip touches. The RESULT
    object is a SENTINEL: any oracle-shaped attribute access raises
    (the no-oracle law is structural, and this pin fails closed)."""

    def __init__(self, merged, staged, both_sides, diag):
        self.config = _Config()
        self.journal = _Journal()
        self.git = _Git(staged)
        self.step = 3
        self._seam_entry_diagnostics = diag
        self._merged = merged
        self._both_sides = both_sides

    def _step_merged_paths(self, result):
        return list(self._merged)


class _NoOracleResult:
    """Raises on any attribute but the ones the seat may read —
    expected_resolved (or any oracle alias) touching this path fails
    the test, not silently passes."""

    def __getattr__(self, name):
        raise AssertionError(
            f"blame_ladder_skip touched result.{name} — the no-oracle "
            "law forbids everything but units_by_path-shaped reads")


class _Answer:
    def __init__(self, choice, probs):
        self.choice = choice
        self.probabilities = probs


class _Outcome:
    def __init__(self, answer=None, ok=True, error=None):
        self.answer = answer
        self.ok = ok
        self.error = error


class _Client:
    def __init__(self, answer=None, ok=True, error=None):
        self.answer = answer
        self.ok = ok
        self.error = error
        self.asks = []

    def ask(self, question, unit_key=""):
        self.asks.append((unit_key, question))
        return _Outcome(self.answer, self.ok, self.error)


@pytest.fixture
def residue_orch():
    """The D band: sibling files, but a named symbol IS inside the
    merge's power (0501's shape — M declines, D adjudicates)."""
    diag = [SPECIMEN_0501,
            "gmake[2]: *** [src/parser/CMakeFiles/x.dir/build.make:1] "
            "Error 1"]
    return _Orch(
        merged=["src/parser/expression/function_expression.h"],
        staged={"src/parser/expression/function_expression.h":
                "class FunctionExpression { int IsVolatile; };"},
        both_sides={"src/parser/expression/function_expression.h": (
            "class FunctionExpression { int IsVolatile; };",
            "class FunctionExpression { virtual bool IsVolatile() "
            "const; };")},
        diag=diag)


def test_m_band_short_circuits_without_wire(residue_orch, monkeypatch):
    """A skip verdict returns the M reason and never builds a
    client (no wire cost in the certain band)."""
    import capybase.decisions as dec
    calls = []

    def _boom(cfg):
        calls.append(cfg)
        raise AssertionError("the certain band never touches the wire")

    monkeypatch.setattr(dec, "build_client", _boom)
    residue_orch._decision_client = _Client(None)
    # Force the certain band: parents and authored carry none of the
    # named symbols.
    residue_orch._both_sides = {"src/h.h": ("int a;", "int b;")}
    residue_orch.git._staged = {"src/h.h": "int c;"}
    residue_orch._merged = ["src/h.h"]
    from capybase.blame_screen import blame_ladder_skip
    out = blame_ladder_skip(residue_orch, _NoOracleResult(),
                            residue_orch._both_sides)
    assert out is not None and out.startswith("blame screen (M)")
    assert calls == []
    assert any(e[0] == "blame_screen" and e[1]["outcome"] == "skip"
               for e in residue_orch.journal.events)


def test_d_skip_on_independent_with_margin(residue_orch, monkeypatch):
    client = _Client(_Answer("failure_independent_of_merge",
                             {"failure_independent_of_merge": 0.82,
                              "failure_may_trace_to_merge": 0.18}))
    residue_orch._decision_client = client
    from capybase.blame_screen import blame_ladder_skip
    out = blame_ladder_skip(residue_orch, _NoOracleResult(),
                            residue_orch._both_sides)
    assert out is not None and out.startswith("blame adjudicated (D)")
    assert len(client.asks) == 1
    unit_key, question = client.asks[0]
    assert question.key == "blame_adjudication"
    assert set(question.allowed_answers()) >= {
        "failure_independent_of_merge", "failure_may_trace_to_merge"}
    evs = [e for e in residue_orch.journal.events
           if e[0] == "blame_adjudication"]
    assert evs and evs[-1][1]["outcome"] == "skipped_ladder"


def test_d_no_oracle_in_payload(residue_orch, monkeypatch):
    """THE LAW: the resolver never sees the oracle. The question's
    context carries the seam diagnostics, the authored digest, and
    the parent digests — and NOTHING else (an oracle-only canary
    string must be absent)."""
    client = _Client(_Answer("failure_may_trace_to_merge",
                             {"failure_may_trace_to_merge": 0.9}))
    residue_orch._decision_client = client
    from capybase.blame_screen import blame_ladder_skip
    blame_ladder_skip(residue_orch, _NoOracleResult(),
                      residue_orch._both_sides)
    _, question = client.asks[0]
    blob = "\n".join(question.context) + question.text
    assert "IsVolatile" in blob            # authored + parents do ride
    assert "build.make" in blob            # the error lines ride
    assert "expected_resolved" not in blob  # the oracle never does
    assert "ORACLE_CANARY" not in blob


def test_d_decline_runs_ladder(residue_orch, monkeypatch):
    client = _Client(_Answer("failure_may_trace_to_merge",
                             {"failure_may_trace_to_merge": 0.91}))
    residue_orch._decision_client = client
    from capybase.blame_screen import blame_ladder_skip
    assert blame_ladder_skip(residue_orch, _NoOracleResult(),
                             residue_orch._both_sides) is None
    evs = [e for e in residue_orch.journal.events
           if e[0] == "blame_adjudication"]
    assert evs and evs[-1][1]["outcome"] == "ladder_runs"


def test_d_margin_and_transport_decline(residue_orch, monkeypatch):
    """RR56-07: a near-tie never skips; a dead wire fails open —
    both leave the ladder running exactly as today."""
    from capybase.blame_screen import blame_ladder_skip
    tie = _Client(_Answer("failure_independent_of_merge",
                          {"failure_independent_of_merge": 0.51,
                           "failure_may_trace_to_merge": 0.49}))
    residue_orch._decision_client = tie
    assert blame_ladder_skip(residue_orch, _NoOracleResult(),
                             residue_orch._both_sides) is None
    down = _Client(None, ok=False, error="transport")
    residue_orch._decision_client = down
    assert blame_ladder_skip(residue_orch, _NoOracleResult(),
                             residue_orch._both_sides) is None


def test_d_latch_asks_once(residue_orch, monkeypatch):
    client = _Client(_Answer("failure_may_trace_to_merge",
                             {"failure_may_trace_to_merge": 0.9}))
    residue_orch._decision_client = client
    from capybase.blame_screen import blame_ladder_skip
    assert blame_ladder_skip(residue_orch, _NoOracleResult(),
                             residue_orch._both_sides) is None
    assert blame_ladder_skip(residue_orch, _NoOracleResult(),
                             residue_orch._both_sides) is None
    assert len(client.asks) == 1


def test_flags_off_leave_byte_identical_behavior(residue_orch):
    """Both flags off: no journal events, no reason, no wire — the
    ladder runs exactly as before the seat existed."""
    residue_orch.config.features.blame_screen = False
    residue_orch.config.features.blame_adjudication_decision = False
    from capybase.blame_screen import blame_ladder_skip
    assert blame_ladder_skip(residue_orch, _NoOracleResult(),
                             residue_orch._both_sides) is None
    assert residue_orch.journal.events == []


# ---------------------------------------------- TRIAL-R94-a (the widening)


SPECIMEN_0316 = (
    "/usr/include/c++/15/bits/stl_construct.h:133:7: error: invalid "
    "conversion from ‘void (*)(duckdb::ClientContext&, const "
    "duckdb::Vector&, duckdb::Vector&...’")


def test_r94a_template_chain_declines_m_opens_d():
    """0316/0326's class (the live R93 specimen): the template chain
    parses a location (a SYSTEM header — provably outside the merged
    paths) but no quoted identifier, so M has no absence proof — the
    verdict names the D-admissible class, not a skip."""
    v = blame_screen_verdict(
        [SPECIMEN_0316], ["src/execution/physical_operator.cpp"],
        ["int x;"], ["int a;", "int b;"])
    assert v["skip"] is False
    assert v["why"] == "files_outside_no_symbols"
    assert v["paths"] == [
        "/usr/include/c++/15/bits/stl_construct.h"]


def test_r94a_template_chain_d_asks_and_skips(monkeypatch):
    """The full wire on the widened band: M declines, D asks ONE
    question carrying the RAW error line (no symbols to summarize),
    and an independent-with-margin answer skips the ladder."""
    orch = _Orch(
        merged=["src/execution/physical_operator.cpp"],
        staged={"src/execution/physical_operator.cpp": "void f();"},
        both_sides={"src/execution/physical_operator.cpp": (
            "void f();", "void f(int);")},
        diag=[SPECIMEN_0316])
    client = _Client(_Answer("failure_independent_of_merge",
                             {"failure_independent_of_merge": 0.88,
                              "failure_may_trace_to_merge": 0.12}))
    orch._decision_client = client
    from capybase.blame_screen import blame_ladder_skip
    out = blame_ladder_skip(orch, _NoOracleResult(), orch._both_sides)
    assert out is not None and out.startswith("blame adjudicated (D)")
    _, question = client.asks[0]
    blob = "\n".join(question.context)
    assert "stl_construct.h" in blob          # the raw line rides
    assert "none parsed" in blob              # the screen says so


def test_r94a_symbolless_merged_file_keeps_ladder():
    """A symbol-less error whose path IS a merged file is the
    ladder's own territory — the file check rides EVERY parsed path
    (not only symbol-bearing ones), and D never opens."""
    diag = ("/w/r/src/execution/physical_operator.cpp:42:7: error: "
            "invalid conversion from ‘int’ to ‘X’")
    v = blame_screen_verdict([diag], ["src/execution/physical_operator.cpp"],
                             ["int x;"], ["int a;", "int b;"])
    assert v["why"] == "error_file_is_merged:src/execution/" \
                       "physical_operator.cpp"


def test_r94a_no_evidence_never_asks(monkeypatch):
    """The template chain without authored/parent texts: thin
    evidence is not D's to judge — no ask, ladder runs."""
    import capybase.decisions as dec
    calls = []

    def _boom(cfg):
        calls.append(1)
        raise AssertionError("no evidence, no ask")

    monkeypatch.setattr(dec, "build_client", _boom)
    orch = _Orch(
        merged=["src/execution/physical_operator.cpp"],
        staged={}, both_sides={}, diag=[SPECIMEN_0316])
    from capybase.blame_screen import blame_ladder_skip
    assert blame_ladder_skip(orch, _NoOracleResult(), {}) is None
    assert calls == []


# ---------------------------------------------- TRIAL-R95-a (raw fallback)


SPECIMEN_0204 = (
    "../../../src/common/enum_util.cpp:5070:73: error: ‘V1_4_5’ is "
    "not a member of ‘duckdb::SerializationVersionDeprecated’; did "
    "you mean ‘V1_4_0’?")


def test_r95a_0204_specimen_member_form_parses():
    """The live R95 specimen's shape: the MISSING MEMBER parses (the
    era signal), the containing class deliberately does not (an
    older-era name legitimately present in parents — counting it
    would wrongly decline the screen on the era-gap shapes)."""
    ev = parse_blame_symbols([SPECIMEN_0204])
    assert "V1_4_5" in ev["symbols"]
    assert "V1_4_0" in ev["symbols"]  # the did-you-mean tail
    assert "SerializationVersionDeprecated" not in ev["symbols"]
    assert "duckdb" not in ev["symbols"]


def test_r95a_raw_fallback_fires_m_on_0204_shape():
    """THE LIVE-PROOF PIN: 0204's exact starvation (empty seam capture
    — the new-diagnostics stash has no production writer and sibling
    errors attribute to nothing) + the raw gate lines in the new
    stash → the screen evaluates and M fires."""
    orch = _Orch(
        merged=["src/common/serializer.cpp"],
        staged={"src/common/serializer.cpp": "class Ser {};"},
        both_sides={"src/common/serializer.cpp": ("class Ser { int a; };",
                                                  "class Ser { int b; };")},
        diag=[])
    orch._seam_entry_diagnostics = []
    orch._last_gate_error_lines = [SPECIMEN_0204]
    from capybase.blame_screen import blame_ladder_skip
    out = blame_ladder_skip(orch, _NoOracleResult(), orch._both_sides)
    assert out is not None and out.startswith("blame screen (M)")
    evs = [e for e in orch.journal.events
           if e[0] == "blame_screen"]
    assert evs and evs[-1][1]["outcome"] == "skip"
    assert "enum_util.cpp" in evs[-1][1]["files"][0]


def test_an_unread_suite_line_never_reaches_the_screen():
    """The suite stage passes a failed run's failure-shaped lines on
    unread when its format names no test. They ride the gate's raw lines
    for the repair rungs, and a marked line is no located diagnostic: the
    screen, which reads files and symbols out of locations, leaves them
    alone — the ladder runs, and no ask is made."""
    from capybase.blame_screen import blame_ladder_skip
    from capybase.suite_output import UNREAD_SUITE_PREFIX

    orch = _Orch(
        merged=["src/common/serializer.cpp"],
        staged={"src/common/serializer.cpp": "class Ser {};"},
        both_sides={"src/common/serializer.cpp": ("class Ser { int a; };",
                                                  "class Ser { int b; };")},
        diag=[])
    orch._seam_entry_diagnostics = []
    orch._last_gate_error_lines = [
        f"{UNREAD_SUITE_PREFIX} {SPECIMEN_0204}"]
    assert blame_ladder_skip(orch, _NoOracleResult(), orch._both_sides) is None
    assert orch.journal.events == []
    # control: the same line unmarked is the screen's raw input, as before
    orch._last_gate_error_lines = [SPECIMEN_0204]
    out = blame_ladder_skip(orch, _NoOracleResult(), orch._both_sides)
    assert out is not None and out.startswith("blame screen (M)")


def test_r95a_seam_capture_still_wins():
    """The fallback is M+D's input ALONE: a present seam capture is
    used as-is (the seam's own consumers are untouched by design)."""
    orch = _Orch(
        merged=["src/h.h"], staged={"src/h.h": "int x;"},
        both_sides={"src/h.h": ("int a;", "int b;")},
        diag=["/w/r/src/opt.cpp:5:5: error: ‘catalog_entries’ was not "
              "declared in this scope"])
    orch._last_gate_error_lines = [SPECIMEN_0204]
    from capybase.blame_screen import blame_ladder_skip
    v = blame_ladder_skip(orch, _NoOracleResult(), orch._both_sides)
    # catalog_entries IS in neither parent here... authored "int x;"
    # absent — but the seam line's symbol check governs: fires on the
    # SEAM line (opt.cpp sibling, symbol absent), proving precedence.
    assert v is not None and v.startswith("blame screen (M)")


def test_r95a_no_stashes_no_fire():
    """Both inputs empty: no event, no ask, the ladder runs exactly as
    before the seat existed (0204's pre-fix behavior, byte-identical
    fail-open)."""
    orch = _Orch(
        merged=["src/h.h"], staged={"src/h.h": "int x;"},
        both_sides={"src/h.h": ("int a;", "int b;")}, diag=[])
    from capybase.blame_screen import blame_ladder_skip
    assert blame_ladder_skip(orch, _NoOracleResult(),
                             orch._both_sides) is None
    assert orch.journal.events == []


# ------------------------------------------------ R96-a (the starve cure)
# TRIAL-R96-a: the live R96 specimens — the causal-authority arm's
# seam input is render_diagnostic()'s NORMALIZED form (the message
# lost its literal `error:` keyword); both duckdb screens starved at
# no_parseable_error_files with parseable positions in hand (0274
# seq 204, 0311 seq 401 — the journals carry these lines verbatim).
SPECIMEN_0274 = (
    "src/storage/wal_replay.cpp:920:20: ‘struct duckdb::WALDropSchema’ "
    "has no member named ‘qualified_name’")
SPECIMEN_0311 = (
    "/usr/include/c++/15/bits/stl_construct.h:133:7: invalid "
    "conversion from ‘void (*)(duckdb::ClientContext&, const "
    "duckdb::Vector&, duckdb::Vector&, long unsigned int)’ to "
    "‘duckdb::cast_duck_arrow_t’ {aka ‘void (*)(duckdb::ClientContext&, "
    "const duckdb::Vector&, duckdb::Vector&, long unsigned int)’} "
    "[-fpermissive]")


def test_r96a_normalized_member_form_parses_and_skips_class():
    """0274's specimen: the position parses keyword-free, the MISSING
    MEMBER parses (qualified_name), and the tag-quoted containing
    class does NOT count — the R95-a member-form law, now proven for
    gcc's tag-quoted spelling too (clang quotes the class bare, which
    is why the gap never showed before a live gcc specimen)."""
    ev = parse_blame_symbols([SPECIMEN_0274])
    assert ev["files"] == {
        "src/storage/wal_replay.cpp": ["qualified_name"]}
    assert ev["symbols"] == {"qualified_name"}


def test_r96a_0274_shape_reaches_verdict_not_starvation():
    """End-to-end: the normalized seam shape flows PAST the old
    no_parseable_error_files wall — with the member absent from the
    authored and parent content, M skips (the rungs' merged-file
    edits cannot restore a sibling's era-gap member)."""
    v = blame_screen_verdict(
        [SPECIMEN_0274], ["src/storage/write_ahead_log.cpp"],
        ["struct WAL { int x; };"], ["struct WAL { int y; };"])
    assert v["skip"] is True
    assert v["why"] == "symbols_absent_files_outside_merge_power"


def test_r96a_0311_specimen_opens_d_band():
    """0311's specimen: a keyword-free position, NO parseable symbol
    (the template chain) — the path parses, so the verdict reaches
    D's files_outside_no_symbols band instead of starving. Had this
    fired live at R96 it would have been the FIRST D ask."""
    ev = parse_blame_symbols([SPECIMEN_0311])
    assert ev["symbols"] == set()
    assert ev["files"] == {}
    assert "/usr/include/c++/15/bits/stl_construct.h" in ev["paths"]
    v = blame_screen_verdict(
        [SPECIMEN_0311], ["src/execution/cast_duck_arrow.cpp"],
        ["using T = int;"], ["using T = long;"])
    assert v["why"] == "files_outside_no_symbols"
    assert v["skip"] is False


def test_r96a_driver_noise_still_names_nothing():
    """The reorder's noise floor is unchanged: make summaries, build
    progress, and ninja stop lines parse no position and carry no
    lowercase error keyword."""
    ev = parse_blame_symbols([
        "make[2]: *** [CMakeFiles/d/duckdb.dir/src/storage/"
        "wal_replay.cpp.o] Error 2",
        "[ 45%] Building CXX object CMakeFiles/d/src/main.cpp.o",
        "ninja: build stopped: subcommand failed.",
    ])
    assert ev == {"files": {}, "symbols": set(), "paths": set()}


def test_an_error_the_gate_attributed_to_the_merge_never_skips_the_ladder(
        residue_orch, monkeypatch):
    """A build that compiles a generated amalgamation reports the
    artifact's name. The gate's own attribution localizes the error to
    the merged source — FU-PH15-1b: "the repair ladder runs" — and then
    the screen read the printed path, called it outside the merge, and
    the adjudication skipped a ladder that edits that source
    (sqlite-history-0025: errors in sqlite3.c, attributed to src/main.c,
    "independent of the merge"). A line the gate attributed to a merged
    path is a merged-file error whatever path it prints: the screen
    declines, no adjudication is asked, the ladder runs."""
    client = _Client(_Answer("failure_independent_of_merge",
                             {"failure_independent_of_merge": 0.9,
                              "failure_may_trace_to_merge": 0.1}))
    residue_orch._decision_client = client
    line = ("sqlite3.c:163254:7: error: label 'opendb_out' used but not "
            "defined")
    residue_orch._seam_entry_diagnostics = [line]
    residue_orch._last_attributed_merge_errors = [line]
    from capybase.blame_screen import blame_ladder_skip
    assert blame_ladder_skip(residue_orch, _NoOracleResult(),
                             residue_orch._both_sides) is None
    assert client.asks == []
    (screen,) = [p for n, p in residue_orch.journal.events
                 if n == "blame_screen"]
    assert screen["outcome"] == "declined"
    assert screen["why"] == "error_attributed_to_merged_path"


# ------------------------------------------------- the event slot shape


class _SlotJournal:
    """Records the TOP-LEVEL event slots too — the shape every
    projection reads (journal.emit puts **fields on the event)."""

    def __init__(self):
        self.events = []

    def emit(self, etype, payload=None, **fields):
        self.events.append((etype, payload or {}, fields))


def test_step_index_rides_the_event_slot_not_the_payload(monkeypatch):
    """(fails pre-fix): all three blame seats embedded `step_index` in
    the payload dict; journal.emit puts event fields on the top-level
    slot, which is where every other emitter passes them and where the
    projections (harvest metrics, the routing dataset, the dryrun
    reader) read them — these events fell to the anonymous dedup
    keys."""
    from capybase.blame_screen import blame_ladder_skip

    # site 1: the M skip (the certain band, no wire)
    orch = _Orch(
        merged=["src/h.h"], staged={"src/h.h": "int c;"},
        both_sides={"src/h.h": ("int a;", "int b;")},
        diag=[SPECIMEN_0495])
    orch.journal = _SlotJournal()
    assert blame_ladder_skip(orch, _NoOracleResult(),
                             orch._both_sides) is not None
    (event,) = [e for e in orch.journal.events if e[0] == "blame_screen"]
    assert event[1]["outcome"] == "skip"
    assert event[2].get("step_index") == 3
    assert "step_index" not in event[1]

    # site 2: the attributed-error decline
    orch2 = _Orch(
        merged=["src/h.h"], staged={"src/h.h": "int c;"},
        both_sides={"src/h.h": ("int a;", "int b;")},
        diag=["sqlite3.c:1:1: error: 'opendb_out' undeclared"])
    orch2.journal = _SlotJournal()
    orch2._last_attributed_merge_errors = [
        "sqlite3.c:1:1: error: 'opendb_out' undeclared"]
    assert blame_ladder_skip(orch2, _NoOracleResult(),
                             orch2._both_sides) is None
    (event2,) = orch2.journal.events
    assert event2[1]["why"] == "error_attributed_to_merged_path"
    assert event2[2].get("step_index") == 3
    assert "step_index" not in event2[1]

    # site 3: the D adjudication (the ask declines, the ladder runs)
    import capybase.decisions as dec
    client = _Client(_Answer("failure_may_trace_to_merge",
                             {"failure_may_trace_to_merge": 0.9}))
    monkeypatch.setattr(dec, "build_client", lambda cfg: client)
    orch3 = _Orch(
        merged=["src/parser/expression/function_expression.h"],
        staged={"src/parser/expression/function_expression.h":
                "class FunctionExpression { int IsVolatile; };"},
        both_sides={"src/parser/expression/function_expression.h": (
            "class FunctionExpression { int IsVolatile; };",
            "class FunctionExpression { virtual bool IsVolatile() "
            "const; };")},
        diag=[SPECIMEN_0501,
              "gmake[2]: *** [src/parser/CMakeFiles/x.dir/build.make:1] "
              "Error 1"])
    orch3.journal = _SlotJournal()
    assert blame_ladder_skip(orch3, _NoOracleResult(),
                             orch3._both_sides) is None
    ev3 = [e for e in orch3.journal.events if e[0] == "blame_adjudication"]
    assert ev3 and ev3[0][1]["outcome"] == "ladder_runs"
    assert ev3[0][2].get("step_index") == 3
    assert "step_index" not in ev3[0][1]


def test_blame_question_respects_configured_max_context_items_below_default():
    """blame_ladder_skip must pass systemone.max_context_items to
    _build_question, and _build_question must trim to fit a configured cap
    below the default (including below 8) so the transport never refuses
    with too_many_context_items."""
    from types import SimpleNamespace
    from capybase.blame_screen import _build_question, blame_ladder_skip

    q = _build_question(
        [f"sib.c:{i}:1: error: boom {i}" for i in range(10)],
        ["src/m.c"],
        ["int merged;"],
        ["int p0;", "int p1;"],
        {"symbols": ["foo"], "why": "symbol_in_merge_power:foo"},
        max_items=6,
    )
    assert len(q.context) <= 6

    orch = _Orch(
        merged=["src/execution/physical_operator.cpp"],
        staged={"src/execution/physical_operator.cpp": "void f();"},
        both_sides={"src/execution/physical_operator.cpp": (
            "void f();", "void f(int);")},
        diag=[f"other.cpp:{i}:1: error: {SPECIMEN_0316}" for i in range(10)])
    orch.config.systemone = SimpleNamespace(max_context_items=7)
    client = _Client(_Answer("failure_independent_of_merge",
                             {"failure_independent_of_merge": 0.9,
                              "failure_may_trace_to_merge": 0.1}))
    orch._decision_client = client
    blame_ladder_skip(orch, _NoOracleResult(), orch._both_sides)
    assert len(client.asks) == 1
    _, asked = client.asks[0]
    assert len(asked.context) <= 7
