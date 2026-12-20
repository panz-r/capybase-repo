"""Whole-file semantic checks: duplicate definitions + unreachable code.

These two checks close the coverage gap surfaced by the live eval against
VibeThinker-3B: a small model that *concatenates* both sides' blocks instead
of merging them produces a file where both sides' content is present (so
BothSidesRepresented and the token-set validators pass) but a class/struct/
assignment is defined twice, or two terminators are stacked (dead code). Both
are "plausible but wrong" merges that previously slipped past every
deterministic validator and would stage for a repo without a test suite.

The checks run in Phase B (``verify_file``), always-on (no config knob — they
mirror the syntax check), severity ``error`` so they feed the whole-file
CEGIS repair loop. Python uses stdlib ``ast`` (catches bare module-level
assignments tree-sitter's enumerate_entities skips); Rust reuses
``structural.duplicate_definitions``.
"""

from __future__ import annotations

import pytest

from capybase.verification import ValidationConfig, VerificationEngine


def _engine() -> VerificationEngine:
    return VerificationEngine.default(ValidationConfig())


def _rust_available() -> bool:
    try:
        from capybase.adapters import structural

        return structural.is_available("rust")
    except Exception:  # noqa: BLE001
        return False


def _cc_available() -> bool:
    try:
        from capybase.adapters import structural

        return structural.is_available("cpp")
    except Exception:  # noqa: BLE001
        return False


def _verify_file(whole: str, language: str = "python", path: str = "app.py",
                 original: str | None = None):
    """Run verify_file with the whole resolved file as a single whole-file span.

    The semantic checks analyze the fully-spliced ``whole``; the span/splice
    plumbing is irrelevant to them, so we feed ``whole`` directly via a
    None-span (whole-file) resolution.

    ``original=None`` passes an EMPTY baseline — the pure detection shape:
    with no pre-merge text known, every duplicate flags. (A marker-free
    non-empty original is its OWN baseline under the pristine-side doctrine —
    see test_pristine_side_duplicate_suppressed — and would suppress these.)
    """
    if original is None:
        original = ""
    return _engine().verify_file(path, language, original, [(None, whole)],
                                 whole_text=whole)


# ---------------------------------------------------------------------------
# Baseline doctrine (pristine-side verifications — the sqlite-0040 fix)
# ---------------------------------------------------------------------------


def test_pristine_side_duplicate_suppressed():
    """A marker-free original is a pure side/pristine text — not a merge.

    Nothing is "merge-introduced", so pre-existing duplicates (sqlite's
    tclsqlite.c defines TTYPE_enum twice inside one function — legal C, one
    per if-block; the ORACLE itself carries it) must NOT flag. This false
    positive silently vetoed the F1 tier-1 takeover in sqlite-0040's
    d40d105a flight (the side compiled rc=0 yet verify failed)."""
    dup_text = (
        "def dbobjcmd(sub):\n"
        "    if sub == 'trace':\n"
        "        class TTYPE_enum: pass\n"
        "    if sub == 'txn':\n"
        "        class TTYPE_enum: pass\n"
    )
    res = _verify_file(dup_text, original=dup_text)
    dup_failures = [f for f in res.hard_failures
                    if "more than once" in str(getattr(f, "message", ""))]
    assert not dup_failures, (
        f"pristine side text falsely flagged: {[str(f.message) for f in dup_failures]}"
    )


def test_merge_introduced_duplicate_still_fires_with_marker_free_original():
    """A marker-free original WITHOUT the duplicate + a whole WITH it = the
    merge introduced it — must still hard-fail (the check's core purpose)."""
    original = "def foo():\n    return 1\n"
    whole = original + "def foo():\n    return 2\n"
    res = _verify_file(whole, original=original)
    assert any("more than once" in str(getattr(f, "message", ""))
               for f in res.hard_failures), (
        f"merge-introduced duplicate not flagged: {[str(getattr(f,'message','')) for f in res.hard_failures]}"
    )


def _dup_failures(res):
    return [f for f in res.hard_failures
            if getattr(f, "validator", "") == "duplicate_definition"]


def test_pristine_side_is_its_own_baseline_against_the_marker_file():
    """The probe seats hand the marker-bearing original, so the diagnostic
    delta compares a pristine side against the pre-conflict file. The
    duplicate check read that same original as its baseline: the base with
    its conflict regions blanked, which carries fewer rows of every name
    the regions repeat (a gtest file's TEST macros above all) — so a side
    that built clean was vetoed as introducing duplicates (fmt-history-0005:
    the replayed side lost its takeover to this check). A whole the caller
    names as a pristine side is its own baseline, whatever `original`
    holds; a merged whole is still measured against the base."""
    if not _cc_available():
        pytest.skip("the C++ parser is not available")
    head = "#include <cstdio>\n#define TEST(suite, name) void suite##_##name()\n"
    side = head + ("TEST(Suite, One) {}\nTEST(Suite, Two) {}\n"
                   "TEST(Suite, Three) {}\nint main() { return 0; }\n")
    marked = head + ("TEST(Suite, One) {}\n<<<<<<< CURRENT\n=======\n"
                     "TEST(Suite, Two) {}\nTEST(Suite, Three) {}\n"
                     ">>>>>>> REPLAYED\nint main() { return 0; }\n")
    # the side named among the pristine side texts (the whole-side probes)
    res = _engine().verify_file("t.cc", "cpp", marked, [],
                                whole_text=side, pristine_side_texts=[side])
    assert not _dup_failures(res), [str(f.message) for f in _dup_failures(res)]
    # the side named by its own keyword (the F1 gates)
    res = _engine().verify_file("t.cc", "cpp", marked, [],
                                whole_text=side, whole_is_pristine_side=True)
    assert not _dup_failures(res), [str(f.message) for f in _dup_failures(res)]
    # control: a MERGED whole keeps the base as its baseline
    res = _engine().verify_file("t.cc", "cpp", marked, [], whole_text=side)
    assert _dup_failures(res), "a merge-introduced duplicate stopped flagging"


def test_pristine_side_unreachable_suppressed_against_the_marker_file():
    """The unreachable-code check gets the same pristine-side exemption its
    twin duplicate-definition check carries: a whole the caller names as a
    pristine side is its own baseline, whatever `original` holds. The
    probe seats hand the marker-bearing original, whose blanking keeps the
    FIRST side's lines live and comments the SECOND side's out — so a
    probed second side's own dead code (legal python, a stale debug line)
    is absent from the baseline's findings and read as merge-introduced:
    a side that compiles clean was vetoed on content its own parent
    carries. A merged whole still flags."""
    side = (
        "def second():\n"
        "    return 2\n"
        "    print('debug')\n"  # dead after the terminator — legal python
    )
    marked = (
        "def first():\n"
        "    return 1\n"
        "<<<<<<< CURRENT\n"
        "=======\n"
        "def second():\n"
        "    return 2\n"
        "    print('debug')\n"
        ">>>>>>> REPLAYED\n"
    )
    _unreachable = lambda res: [f for f in res.hard_failures
                                if f.validator == "unreachable_code"]
    # the side named by its own keyword (the probe seats' spelling)
    res = _engine().verify_file("m.py", "python", marked, [],
                                whole_text=side, whole_is_pristine_side=True)
    assert not _unreachable(res), [str(f.message) for f in _unreachable(res)]
    # control: a MERGED whole is still measured against the blanked base
    res = _engine().verify_file("m.py", "python", marked, [], whole_text=side)
    assert _unreachable(res), (
        "a merge-introduced stacked return stopped flagging")


def test_pristine_side_lsp_diagnostics_suppressed_against_the_marker_file(
        monkeypatch):
    """The LSP-diagnostics check gets the same pristine-side exemption its
    two twin whole-file checks carry: a whole the caller names as a pristine
    side is its own baseline, whatever `original` holds. Its baseline is the
    same blanked original — which keeps the FIRST side's lines live and
    comments the SECOND side's out — so a probed second side's own finding
    (a name its parent never declared) is absent from that baseline and
    reads as merge-introduced, severity error: the veto shape both twins
    closed. A merged whole is still measured against the blanked base."""
    import capybase.adapters.lsp as lsp_mod

    def _stub_runner(language, config=None):
        class _StubRunner:
            def check(self, source, *, path, repo_root):
                diags = [
                    lsp_mod.Diagnostic(
                        severity="error", line=i,
                        message="Undefined name 'undefined_own'")
                    for i, line in enumerate(source.splitlines())
                    if "undefined_own" in line
                    and not line.lstrip().startswith("#")
                ]
                return lsp_mod.Diagnostics(checked=True, tool="stub",
                                           diagnostics=diags)
        return _StubRunner()

    monkeypatch.setattr(lsp_mod, "runner_for", _stub_runner)
    side = "def second():\n    return undefined_own\n"
    marked = (
        "def first():\n"
        "    return 1\n"
        "<<<<<<< CURRENT\n"
        "=======\n"
        "def second():\n"
        "    return undefined_own\n"
        ">>>>>>> REPLAYED\n"
    )
    _lsp = lambda res: [f for f in res.hard_failures
                        if f.validator == "lsp_diagnostics"]
    engine = VerificationEngine.default(
        ValidationConfig(enable_lsp_diagnostics=True))
    # the side named among the pristine side texts (the whole-side probes)
    res = engine.verify_file("m.py", "python", marked, [],
                             whole_text=side, pristine_side_texts=[side])
    assert not _lsp(res), [str(f.message) for f in _lsp(res)]
    # the side named by its own keyword (the F1 gates)
    res = engine.verify_file("m.py", "python", marked, [],
                             whole_text=side, whole_is_pristine_side=True)
    assert not _lsp(res), [str(f.message) for f in _lsp(res)]
    # both spellings together (the tier-2 ballot's shape)
    res = engine.verify_file(
        "m.py", "python", marked, [], whole_text=side,
        pristine_side_texts=[side], whole_is_pristine_side=True)
    assert not _lsp(res), [str(f.message) for f in _lsp(res)]
    # control: a MERGED whole is still measured against the blanked base
    res = engine.verify_file("m.py", "python", marked, [], whole_text=side)
    assert _lsp(res), "a side's own diagnostic stopped flagging"


def test_an_error_a_side_already_carried_is_no_merge_introduction_for_the_lsp_check(
        monkeypatch):
    """REPLAYED adds a function that uses a name nothing declares; the base
    never had the function; the merge keeps REPLAYED's function as it
    stands and CURRENT's. The undefined name is the side's own, carried
    before the merge: the blanked base keeps the first side's lines live
    and comments the second's out, so it has no row for it, and the LSP
    check hard-failed a merge that changed nothing there. The twin
    checks' law — a side's own file is a baseline in the same sense — is
    this check's too; each side is one more run of the tool. A side the
    tool does not check abstains the check, as an unchecked base does:
    deltaed without that side, its own errors read as new."""
    import re as _re
    import capybase.adapters.lsp as lsp_mod

    checked_for: list[str] = []

    class _StubRunner:
        # a source carrying this text is one the tool fails to check
        unchecked_token: "str | None" = None

        def check(self, source, *, path, repo_root):
            checked_for.append(source)
            if self.unchecked_token and self.unchecked_token in source:
                return lsp_mod.Diagnostics(checked=False, tool="stub")
            diags = []
            for i, line in enumerate(source.splitlines()):
                if line.lstrip().startswith("#"):
                    continue
                hit = _re.search(r"undefined_\w+", line)
                if hit:
                    diags.append(lsp_mod.Diagnostic(
                        severity="error", line=i,
                        message=f"Undefined name '{hit.group(0)}'"))
            return lsp_mod.Diagnostics(checked=True, tool="stub",
                                       diagnostics=diags)

    monkeypatch.setattr(lsp_mod, "runner_for",
                        lambda language, config=None: _StubRunner())
    base = "def other():\n    return 0\n"
    replayed = base + "def added():\n    return undefined_own\n"
    current = base + "def extra():\n    return 2\n"
    merged = (base + "def added():\n    return undefined_own\n"
              + "def extra():\n    return 2\n")
    marked = (base + "<<<<<<< CURRENT\n" + "def extra():\n    return 2\n"
              "=======\ndef added():\n    return undefined_own\n"
              ">>>>>>> REPLAYED\n")
    engine = VerificationEngine.default(
        ValidationConfig(enable_lsp_diagnostics=True))
    _lsp = lambda res: [f for f in res.hard_failures
                        if f.validator == "lsp_diagnostics"]
    res = engine.verify_file(
        "app.py", "python", marked, [], whole_text=merged,
        pristine_side_texts=[current, replayed])
    assert not _lsp(res), [str(f.message) for f in _lsp(res)]
    assert res.features["lsp_checked"] is True
    assert res.features["lsp_new_error_count"] == 0
    assert res.features["lsp_error_count"] == 1
    # each side ran once, beside the blanked base and the whole
    assert len(checked_for) == 4, checked_for
    assert checked_for.count(replayed) == 1
    assert checked_for.count(current) == 1
    # without the sides on record the blanked base is the only baseline
    del checked_for[:]
    res = engine.verify_file("app.py", "python", marked, [], whole_text=merged)
    assert len(_lsp(res)) == 1, [str(f.message) for f in _lsp(res)]
    assert res.features["lsp_new_error_count"] == 1
    assert len(checked_for) == 2, checked_for
    # a name the merge itself left undefined is still the check's own
    # target: a function no side carries
    orphan = merged + "def made():\n    return undefined_merge\n"
    res = engine.verify_file(
        "app.py", "python", marked, [], whole_text=orphan,
        pristine_side_texts=[current, replayed])
    assert [str(f.message) for f in _lsp(res)] == [
        "LSP introduced: 1 new error(s): "
        "Undefined name 'undefined_merge' (line 8)"], [
        str(f.message) for f in _lsp(res)]
    assert res.features["lsp_new_error_count"] == 1
    # a side the tool does not check: the base and the whole were checked
    # and still the check abstains, rather than read the side's own
    # errors as new (the token is in CURRENT's file alone)
    _StubRunner.unchecked_token = "return 0\ndef extra"
    del checked_for[:]
    res = engine.verify_file(
        "app.py", "python", marked, [], whole_text=merged,
        pristine_side_texts=[current, replayed])
    assert not _lsp(res), [str(f.message) for f in _lsp(res)]
    assert res.features["lsp_checked"] is False
    assert res.features["lsp_new_error_count"] == 0


def test_the_pristine_side_seats_name_the_side_they_verify():
    """Every seat that verifies a PRISTINE side as the whole text against
    the marker-bearing original names that side for the duplicate check —
    the F1 gates (the tier-1 takeover's check, the compile-clean probe of
    both sides, the tier-2 ballot's check, the tier-2 micro-repair's
    re-verify of the side-derived patched whole), the phase-2 whole-side
    fallback and the no-progress rescue's compiling-side probe. Without
    the name the check measured the side against the pre-conflict base
    and vetoed compiling sides. (The seats that pass
    ``pristine_side_texts`` with the side itself need no name: the check
    reads the membership. The deletion-respect swap was this inventory's
    seventh seat; it names its side among the pristine-side texts now —
    that arms the repair exemption a pristine side is owed — and its
    family lives in its own module; the seat is pinned there, below.)"""
    import ast
    import inspect

    from capybase import deletion_respect, orchestrator

    def _verify_calls(module):
        for node in ast.walk(ast.parse(inspect.getsource(module))):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "verify_file"):
                yield ({k.arg: k.value for k in node.keywords},
                       node.args[2] if len(node.args) > 2 else None)

    # the texts the seats verify as a pristine side, by the name they carry
    side_names = {"_f1_text", "_side_text", "_f2_text", "_np_st", "cur",
                  "_patched"}
    named = {}
    for kws, baseline in _verify_calls(orchestrator):
        whole = kws.get("whole_text")
        if (isinstance(whole, ast.Name) and whole.id in side_names
                and baseline is not None
                and "original_worktree_text" in ast.unparse(baseline)
                and "pristine_side_texts" not in kws):
            keyword = kws.get("whole_is_pristine_side")
            assert isinstance(keyword, ast.Constant) and keyword.value is True, (
                ast.unparse(node)[:160])
            named[(whole.id, ast.unparse(baseline))] = True
    assert set(named) == {
        ("_f1_text", "units[0].original_worktree_text or _base_f1 or ''"),
        ("_side_text", "units[0].original_worktree_text or _base_f1 or ''"),
        ("_f2_text", "units[0].original_worktree_text or _base_f1 or ''"),
        ("_patched", "units[0].original_worktree_text or _base_f1 or ''"),
        ("_side_text", "unit.original_worktree_text or _base_p2 or ''"),
        ("_np_st", "unit.original_worktree_text or _np_base or ''"),
    }, set(named)
    # the deletion-respect swap, in its own module: the side it verifies
    # is named among the pristine-side texts
    swap = [(kws, baseline) for kws, baseline in
            _verify_calls(deletion_respect)
            if isinstance(kws.get("whole_text"), ast.Name)
            and kws["whole_text"].id == "cur"]
    assert len(swap) == 1, len(swap)
    kws, baseline = swap[0]
    assert "original_worktree_text" in ast.unparse(baseline)
    assert ast.unparse(kws["whole_is_pristine_side"]) == "True"
    assert ast.unparse(kws["pristine_side_texts"]) == "[cur]"


def test_side_derived_micro_repair_whole_takes_the_pristine_exemption(
        tmp_path):
    """The tier-2 micro-repair re-verifies a side-DERIVED whole: the chosen
    pristine side plus one declaration taken verbatim from the other
    side. Nothing in that text is merge-introduced, so the re-verify must
    buy the same exemption the seat's own first verify (and the tier-1
    and Phase-B verifies, and the D11 fallback's ``pristine_side_texts``
    spelling) already carry. Without it the re-verify measured the
    patched side against the marker-blanked original, whose blanking
    removes the side's own TEST rows: a micro-repair that FIXED the real
    compile error (the undeclared ``helper_maker``, named by the
    authoritative build oracle — the standalone gate tolerates
    out-of-context resolution artifacts by doctrine) was declined on the
    side's own gtest macros read as merge-introduced duplicates, and the
    file fell to the wholesale-other-side fallback or the escalation.
    This is the boundary the seat's two verify calls sit on, end to
    end."""
    if not _cc_available():
        pytest.skip("the C++ parser is not available")
    import shutil
    if shutil.which("g++") is None:
        pytest.skip("g++ not installed")
    from capybase.config import ValidationConfig
    from capybase.verification import (
        VerificationEngine,
        inject_symbol_declaration,
        parse_missing_symbols,
    )
    marked = (
        "#include <cstdio>\n"
        "<<<<<<< CURRENT\n"
        "=======\n"
        "#define TEST(suite, name) void suite##_##name()\n"
        "TEST(S, A) {}\n"
        "TEST(S, B) {}\n"
        "int main() {\n"
        "    int v = helper_maker(3);\n"
        "    return v;\n"
        "}\n"
        ">>>>>>> REPLAYED\n"
    )
    side = (
        "#include <cstdio>\n"
        "#define TEST(suite, name) void suite##_##name()\n"
        "TEST(S, A) {}\n"
        "TEST(S, B) {}\n"
        "int main() {\n"
        "    int v = helper_maker(3);\n"
        "    return v;\n"
        "}\n"
    )
    other = (
        "#include <cstdio>\n"
        "int helper_maker(int v);\n"
        "int main() {\n"
        "    int v = helper_maker(4) + 1;\n"
        "    return v;\n"
        "}\n"
    )
    # the authoritative whole-tree oracle (no out-of-context tolerance):
    # the build command sees the resolved file at its real repo path
    eng = VerificationEngine.default(
        ValidationConfig(cc_build_command="g++ -fsyntax-only t.cc"))
    root = str(tmp_path)
    # the seat's first verify carries the exemption: it must fail on the
    # REAL compile error (the undeclared helper_maker), not on the side's
    # own rows
    first = eng.verify_file("t.cc", "cpp", marked, [], repo_root=root,
                            whole_text=side, whole_is_pristine_side=True)
    assert not first.passed, [str(f.message) for f in first.hard_failures]
    first_syn = [f for f in first.hard_failures if f.validator == "syntax"]
    assert first_syn, [str(f.message) for f in first.hard_failures]
    assert "helper_maker" in " ".join(f.message for f in first_syn)
    # the micro-repair: the arm parses the missing symbol out of the
    # first verify's messages and copies the declaration verbatim from
    # the other side's text
    syms = parse_missing_symbols(
        "\n".join(str(f.message) for f in first_syn), "cpp")
    assert syms == ["helper_maker"], syms
    # the arm's line scan takes the first other-side line naming the
    # symbol and ending with ";" — the prototype, verbatim
    assert "int helper_maker(int v);" in other
    patched = inject_symbol_declaration(side, "int helper_maker(int v);",
                                        "cpp")
    assert patched is not None and patched != side
    # the re-verify WITHOUT the exemption — the seat's old spelling: the
    # compile error is FIXED, and the build oracle passed the file. The
    # finder still reads the side's own TEST rows as duplicates; where the
    # compiler judged the file it is advisory, and what declined the whole
    # before — a false error beside a passing compile — declines nothing.
    pv_no_keyword = eng.verify_file("t.cc", "cpp", marked, [], repo_root=root,
                                    whole_text=patched)
    assert not [f for f in pv_no_keyword.hard_failures
                if f.validator == "syntax"], (
        [str(f.message) for f in pv_no_keyword.hard_failures])
    assert not [f for f in pv_no_keyword.hard_failures
                if f.validator == "duplicate_definition"], (
        [str(f.message) for f in pv_no_keyword.hard_failures])
    advisories = [w for w in pv_no_keyword.warnings
                  if w.validator == "duplicate_definition"]
    assert advisories and all("TEST" in w.message for w in advisories)
    assert pv_no_keyword.passed, pv_no_keyword.hard_failures
    # with the exemption — the seat's fixed spelling — the side-derived
    # whole is its own baseline: the same pass, and the finder has nothing
    # to say of it
    pv = eng.verify_file("t.cc", "cpp", marked, [], repo_root=root,
                         whole_text=patched, whole_is_pristine_side=True)
    assert pv.passed, (
        f"the re-verify declined a side-derived whole: "
        f"{[str(f.message) for f in pv.hard_failures]}")
    assert not [w for w in pv.warnings
                if w.validator == "duplicate_definition"]


# ---------------------------------------------------------------------------
# Duplicate definitions (Python)
# ---------------------------------------------------------------------------

def test_duplicate_class_caught():
    """The py_multi_unit live-eval failure: a class defined twice."""
    whole = (
        'ENABLED_SERVICES = ["core", "cli", "scheduler", "reloader"]\n\n\n'
        'class ServiceConfig:\n    name = "capybase"\n\n\n'
        'FEATURE_FLAGS = {\n    "cache": "off",\n    "metrics": "off",\n}\n\n\n'
        'class ServiceConfig:\n    name = "capybase"\n\n\n'
        'FEATURE_FLAGS = {\n    "cache": "on",\n    "metrics": "on",\n}\n'
    )
    res = _verify_file(whole)
    assert not res.passed
    dup_failures = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    # RR39-03 moved-law carry: the CLASS duplicate stays hard; the
    # bare-assignment (variable) duplicate rides the WARNINGS list now
    # — severity is a routing key at the Phase-B boundary ("even NEW
    # variable duplicates won't block a correct merge"), and this test
    # pinned the dead demotion's shape (a warning-severity failure
    # sitting inside hard_failures).
    names = {f.detail["name"] for f in dup_failures}
    assert "ServiceConfig" in names
    warn_names = {w.detail.get("name") for w in res.warnings
                  if w.validator == "duplicate_definition"}
    assert "FEATURE_FLAGS" in warn_names
    assert len(dup_failures) == 1
    assert res.features.get("duplicate_definition_checked") is True
    assert res.features.get("duplicate_definition_count") == 2


def test_duplicate_function_caught():
    """Two module-level functions with the same name collide."""
    whole = (
        "def helper():\n    return 1\n\n"
        "def helper():\n    return 2\n"
    )
    res = _verify_file(whole)
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert len(dup) == 1
    assert dup[0].detail["name"] == "helper"
    assert dup[0].detail["kind"] == "function"


def test_duplicate_assignment_caught():
    """A bare module-level assignment defined twice (tree-sitter misses these).
    Variable reassignment is LEGAL Python (config overrides, etc.) so it's
    severity WARNING (feeds the risk engine) not ERROR (hard-reject).
    RR39-03 moved-law carry: the warning now actually ROUTES to the
    warnings list — `passed` stays True (this test pinned the dead
    demotion's shape: a warning-severity failure inside hard_failures
    rejecting the legal shape)."""
    whole = 'MAX_RETRIES = 3\nMAX_RETRIES = 5\n'
    res = _verify_file(whole)
    assert res.passed, "variable reassignment must not block the merge"
    dup = [w for w in res.warnings if w.validator == "duplicate_definition"]
    assert len(dup) == 1
    assert dup[0].detail == {"kind": "variable", "name": "MAX_RETRIES", "lines": [1, 2]}


def test_duplicate_definition_message_has_line_for_attribution():
    """The failure message leads with 'line N' so _attribute_whole_file_failure
    routes the repair to the right unit."""
    whole = "def f():\n    return 1\n\ndef f():\n    return 2\n"
    res = _verify_file(whole)
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"][0]
    # The SECOND occurrence (line 4) is the duplicate; the message leads with it.
    assert dup.message.startswith("line 4:")
    assert "defined more than once" in dup.message


def test_clean_merge_no_duplicates():
    """The correct py_multi_unit merge: single definitions, both sides' values."""
    whole = (
        'ENABLED_SERVICES = ["core", "cli", "scheduler", "reloader"]\n\n\n'
        'class ServiceConfig:\n    name = "capybase"\n\n\n'
        'FEATURE_FLAGS = {\n    "cache": "on",\n    "metrics": "on",\n}\n'
    )
    res = _verify_file(whole)
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert dup == []
    assert res.features.get("duplicate_definition_count") == 0


def test_same_name_in_different_scopes_not_duplicate():
    """A method ``foo`` in two different classes is NOT a collision."""
    whole = (
        "class A:\n    def make(self):\n        return 1\n\n"
        "class B:\n    def make(self):\n        return 2\n"
    )
    res = _verify_file(whole)
    assert [f for f in res.hard_failures if f.validator == "duplicate_definition"] == []


# ---------------------------------------------------------------------------
# Duplicate definitions (Rust, via structural.duplicate_definitions)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not _rust_available(), reason="abstract parser unavailable for rust"
)
def test_rust_duplicate_method_in_impl_caught():
    """Two fns with the same name in ONE impl collide."""
    whole = (
        "pub struct Config { pub x: u32 }\n\n"
        "impl Config {\n"
        "    pub fn new() -> Self { Config { x: 1 } }\n"
        "    pub fn label(&self) -> String { String::new() }\n"
        "    pub fn new() -> Self { Config { x: 2 } }\n"
        "}\n"
    )
    res = _verify_file(whole, language="rust", path="src/c.rs")
    assert not res.passed
    if res.features.get("syntax_checked"):
        # the standalone compile ran: rustc names the duplicate itself, and
        # its line is the failure — the finder's copy of it is advisory
        compiler = [f for f in res.hard_failures if f.validator == "syntax"]
        assert compiler and "duplicate definitions with name `new`" in (
            compiler[0].message), compiler
        advisory = [w for w in res.warnings
                    if w.validator == "duplicate_definition"]
        assert len(advisory) == 1 and advisory[0].detail["name"] == "new"
    else:
        # no toolchain: the finder is the file's only judge
        dup = [f for f in res.hard_failures
               if f.validator == "duplicate_definition"]
        assert len(dup) == 1
        assert dup[0].detail["name"] == "new"


@pytest.mark.skipif(
    not _rust_available(), reason="abstract parser unavailable for rust"
)
def test_rust_same_fn_in_different_impls_not_duplicate():
    """``fn make`` in two distinct impls is NOT a collision (per-scope)."""
    whole = (
        "impl A { pub fn make() -> A { A {} } }\n"
        "impl B { pub fn make() -> B { B {} } }\n"
    )
    res = _verify_file(whole, language="rust", path="src/c.rs")
    assert [f for f in res.hard_failures if f.validator == "duplicate_definition"] == []


# ---------------------------------------------------------------------------
# Duplicate definitions (C/C++, via structural.duplicate_definitions)
# ---------------------------------------------------------------------------

@pytest.mark.skipif(
    not _cc_available(), reason="abstract parser unavailable for c/cpp"
)
def test_c_duplicate_function_caught():
    """Two C functions with the same name at file scope collide. This is the
    safety net for entity-merge / insertion-union: if a merge concatenates both
    sides' additions and a function name collides, the verifier catches it
    (previously C/C++ hit the ``else: return`` no-op branch)."""
    whole = (
        "int compute(int n) { return n + 1; }\n\n"
        "int compute(int n) { return n + 2; }\n"
    )
    res = _verify_file(whole, language="c", path="src/c.c")
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert len(dup) == 1
    assert dup[0].detail["name"] == "compute"
    assert res.features.get("duplicate_definition_checked") is True


@pytest.mark.skipif(
    not _cc_available(), reason="abstract parser unavailable for c/cpp"
)
def test_cpp_duplicate_class_caught():
    """Two C++ classes with the same name collide."""
    whole = (
        "class Config {\npublic:\n    int x;\n};\n\n"
        "class Config {\npublic:\n    int y;\n};\n"
    )
    res = _verify_file(whole, language="cpp", path="src/c.cpp")
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert len(dup) == 1
    assert dup[0].detail["name"] == "Config"


@pytest.mark.skipif(
    not _cc_available(), reason="abstract parser unavailable for c/cpp"
)
def test_c_forward_decl_plus_definition_not_flagged():
    """A forward declaration (``;``-terminated, no body) followed by the real
    definition (``{``-bodied) is the normal C/C++ header pattern and must NOT be
    flagged as a duplicate. Regression: the validator previously keyed on
    ``(kind, name)`` alone, treating decl+def as a collision."""
    whole = (
        "int compute(int n);\n\n"
        "int compute(int n) { return n + 1; }\n"
    )
    res = _verify_file(whole, language="c", path="src/c.c")
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert len(dup) == 0, f"decl+def should not be flagged: {dup}"


@pytest.mark.skipif(
    not _cc_available(), reason="abstract parser unavailable for c/cpp"
)
def test_c_definition_then_forward_decl_not_flagged():
    """The reverse order (definition first, then a forward declaration) must
    also pass. Regression for an asymmetry: the parser's top-level dedup
    happened to suppress this order but not decl-then-def."""
    whole = (
        "int compute(int n) { return n + 1; }\n\n"
        "int compute(int n);\n"
    )
    res = _verify_file(whole, language="c", path="src/c.c")
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert len(dup) == 0, f"def+decl should not be flagged: {dup}"


@pytest.mark.skipif(
    not _cc_available(), reason="abstract parser unavailable for c/cpp"
)
def test_c_two_real_definitions_still_caught():
    """Two real definitions (both ``{``-bodied) of the same function are still
    flagged — the decl/def exemption only applies when at most one is a
    definition."""
    whole = (
        "int compute(int n);\n\n"
        "int compute(int n) { return n + 1; }\n\n"
        "int compute(int n) { return n + 2; }\n"
    )
    res = _verify_file(whole, language="c", path="src/c.c")
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert len(dup) == 1
    assert dup[0].detail["name"] == "compute"


_C_TWO_DEFINITIONS = (
    "int compute(int n);\n\n"
    "int compute(int n) { return n + 1; }\n\n"
    "int compute(int n) { return n + 2; }\n"
)


def _verify_with_build(tmp_path, cmd: str):
    """The two-definitions file against a build command. The standalone
    syntax preflight is off: the pin is about the build stage's own word,
    and a single-file compile would judge this file on its own."""
    eng = VerificationEngine.default(ValidationConfig(
        cc_build_command=cmd, enable_syntax_preflight=False))
    return eng.verify_file(
        "src/c.c", "c", "", [(None, _C_TWO_DEFINITIONS)],
        repo_root=str(tmp_path), whole_text=_C_TWO_DEFINITIONS)


def _silent_cmake(tmp_path) -> str:
    """A build command named as cmake that prints nothing and exits 0 —
    what `cmake --build build` does on a tree whose default target
    compiles nothing."""
    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    exe = bindir / "cmake"
    exe.write_text("#!/bin/sh\nexit 0\n")
    exe.chmod(0o755)
    return f"{exe} --build build"


@pytest.mark.skipif(
    not _cc_available(), reason="abstract parser unavailable for c/cpp"
)
def test_the_finder_stays_the_judge_where_the_build_ran_no_recipe(tmp_path):
    """nlohmann-json-history-0030: both sides added one function, the merge
    spliced the two headers one inside the other's body, and the file
    gate's build tree compiles no translation unit that reads the header
    (a header-only library, its tests off) — the build printed nothing,
    exited 0, and that pass was taken for the compiler's verdict. The
    finder saw the duplicate and filed it as a warning; the file passed the
    gate; the suite could not compile it. The case had passed at similarity
    1.0 while the finder's finding was its failure.

    A build that ran no recipe gave the compiler no file to judge. There
    the finder is the file's only judge and its finding is an error, in
    the driver's silence and in each build tool's own word for idleness.
    A compiler's silence is not among them: it succeeds silently."""
    for cmd in (
            _silent_cmake(tmp_path),
            "echo \"make: Nothing to be done for 'all'.\"",
            "echo '[100%] Built target c'",
            "echo 'ninja: no work to do.'"):
        res = _verify_with_build(tmp_path, cmd)
        errors = [f for f in res.hard_failures
                  if f.validator == "duplicate_definition"]
        assert len(errors) == 1 and errors[0].detail["name"] == "compute", (
            cmd, [(f.validator, f.severity) for f in res.hard_failures],
            res.features)
        assert res.features.get("syntax_build_ran_nothing") is True, (
            cmd, res.features)
        assert not res.passed


@pytest.mark.skipif(
    not _cc_available(), reason="abstract parser unavailable for c/cpp"
)
def test_where_a_recipe_ran_the_compiler_stays_the_authority(tmp_path):
    """The other side of the law, unchanged: a build that ran a recipe read
    the file and its exit 0 is the compiler's verdict — the finder's
    finding is advisory there, whatever the tool's idle notices say."""
    res = _verify_with_build(tmp_path, "echo 'CC src/c.o'")
    assert "syntax_build_ran_nothing" not in res.features
    assert not [f for f in res.hard_failures
                if f.validator == "duplicate_definition"], (
        [str(f.message) for f in res.hard_failures])
    advisories = [w for w in res.warnings
                  if w.validator == "duplicate_definition"]
    assert len(advisories) == 1, res.warnings
    assert res.passed, [str(f.message) for f in res.hard_failures]


@pytest.mark.skipif(
    not _cc_available(), reason="abstract parser unavailable for c/cpp"
)
def test_a_make_that_ran_a_silenced_recipe_is_not_an_idle_build(tmp_path):
    """Bare make's own line is the per-recipe echo, and a recipe prefixed
    ``@`` — or spelled ``$(Q)``, the kbuild style — runs without it. Over
    such a tree the gate marked a build that ran a recipe as one that ran
    nothing, and the finder, which defers to the compiler on the legal
    name-keyed class, filed the two definitions as an error again. A
    driver's silence is its word for idleness only where the tool cannot
    run a recipe silently: cmake prints its progress and ninja numbers
    its work."""
    import shutil
    if shutil.which("make") is None:
        pytest.skip("make not installed")
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / "c.c").write_text(_C_TWO_DEFINITIONS)
    (tmp_path / "Makefile").write_text("all:\n\t@test -f src/c.c\n")
    res = _verify_with_build(tmp_path, "make")
    assert "syntax_build_ran_nothing" not in res.features, res.features
    errors = [f for f in res.hard_failures
              if f.validator == "duplicate_definition"]
    assert errors == [], [(f.validator, f.severity) for f in res.hard_failures]
    advisories = [w for w in res.warnings
                  if w.validator == "duplicate_definition"]
    assert len(advisories) == 1, res.warnings
    assert res.passed, [str(f.message) for f in res.hard_failures]
    # make's own word for idleness is still marked, whatever the recipe
    idle = _verify_with_build(
        tmp_path, "echo \"make: Nothing to be done for 'all'.\"")
    assert idle.features.get("syntax_build_ran_nothing") is True, idle.features


# ---------------------------------------------------------------------------
# Unreachable code (Python)
# ---------------------------------------------------------------------------

def test_a_side_s_own_dead_line_is_no_merge_introduction_for_the_unreachable_check(
):
    """REPLAYED adds a function and a debug line after its return; the base
    never had the function; the merge keeps REPLAYED's function as it stands
    and CURRENT's. The dead line is the side's own, carried before the
    merge: the blanked base keeps the first side's lines live and comments
    the second's out, so it has no row for it, and the check hard-failed a
    merge that changed nothing there. The twin duplicate check's law — a
    merge is held to no more of a name than the most any one of the three
    texts carries — is this check's too."""
    base = "def other():\n    return 0\n"
    replayed = base + ("def added():\n    return 1\n"
                       "    print('debug')\n")
    current = base + "def extra():\n    return 2\n"
    merged = (base + "def added():\n    return 1\n    print('debug')\n"
              + "def extra():\n    return 2\n")
    marked = (base + "<<<<<<< CURRENT\n" + "def extra():\n    return 2\n"
              "=======\ndef added():\n    return 1\n    print('debug')\n"
              ">>>>>>> REPLAYED\n")
    res = _engine().verify_file(
        "app.py", "python", marked, [], whole_text=merged,
        pristine_side_texts=[current, replayed])
    dead = [f for f in res.hard_failures if f.validator == "unreachable_code"]
    assert dead == [], [f.message for f in dead]
    assert res.features["unreachable_code_count"] == 0
    # without the sides on record the blanked base is the only baseline
    res = _engine().verify_file("app.py", "python", marked, [],
                                whole_text=merged)
    dead = [f.message for f in res.hard_failures
            if f.validator == "unreachable_code"]
    assert len(dead) == 1 and dead[0].endswith("after return in added()"), dead
    # a stacked return the merge made is still the check's own target: two
    # dead lines in a function no side carries two of
    stacked = (base + "def added():\n    return 1\n    print('one')\n"
               "    print('two')\n")
    res = _engine().verify_file(
        "app.py", "python", marked, [], whole_text=stacked,
        pristine_side_texts=[current, replayed])
    dead = [f.message for f in res.hard_failures
            if f.validator == "unreachable_code"]
    assert len(dead) == 1 and dead[0].endswith("after return in added()"), dead


def test_unreachable_after_return_caught():
    """The py_simple live-eval failure: two stacked returns."""
    whole = "def greet():\n    return 'hi'\n    return 'howdy'\n"
    res = _verify_file(whole)
    unreach = [f for f in res.hard_failures if f.validator == "unreachable_code"]
    assert len(unreach) == 1
    assert unreach[0].detail == {"function": "greet", "terminator": "return", "line": 3}
    assert res.features.get("unreachable_code_count") == 1


def test_unreachable_message_has_line_for_attribution():
    whole = "def f():\n    return 1\n    x = 2\n"
    res = _verify_file(whole)
    unreach = [f for f in res.hard_failures if f.validator == "unreachable_code"][0]
    assert unreach.message.startswith("line 3:")


def test_unreachable_after_raise_caught():
    whole = "def f():\n    raise ValueError()\n    cleanup()\n"
    res = _verify_file(whole)
    unreach = [f for f in res.hard_failures if f.validator == "unreachable_code"]
    assert len(unreach) == 1
    assert unreach[0].detail["terminator"] == "raise"


def test_return_then_pass_not_flagged():
    """An idiomatic ``return`` followed by ``pass``/docstring is NOT unreachable."""
    whole = (
        "def stub():\n    return None\n    pass\n"
        "def with_doc():\n    return 1\n    'trailing docstring'\n"
    )
    res = _verify_file(whole)
    assert [f for f in res.hard_failures if f.validator == "unreachable_code"] == []


def test_terminator_in_branch_does_not_flag_siblings():
    """A return inside an if-branch must not mark the following sibling dead."""
    whole = (
        "def f(x):\n"
        "    if x:\n        return 1\n"
        "    return 2\n"
    )
    res = _verify_file(whole)
    assert [f for f in res.hard_failures if f.validator == "unreachable_code"] == []


def test_unreachable_nested_function_scanned():
    """Unreachable code inside a nested (inner) function is still found."""
    whole = (
        "def outer():\n"
        "    def inner():\n"
        "        return 1\n"
        "        return 2\n"
        "    return inner\n"
    )
    res = _verify_file(whole)
    unreach = [f for f in res.hard_failures if f.validator == "unreachable_code"]
    assert len(unreach) == 1
    assert unreach[0].detail["function"] == "inner"


# ---------------------------------------------------------------------------
# Graceful degradation
# ---------------------------------------------------------------------------

def test_other_language_is_noop():
    """A language with no check (e.g. javascript) degrades to a silent pass."""
    res = _verify_file("var x = 1;\n", language="javascript")
    assert res.features.get("duplicate_definition_checked") is False
    assert res.features.get("unreachable_code_checked") is False
    # No semantic-check failures (and no syntax check for JS either).
    assert [f for f in res.hard_failures if f.validator in
            ("duplicate_definition", "unreachable_code")] == []


def test_syntax_error_does_not_crash_semantic_checks():
    """A file that doesn't parse: the syntax check reports it, the semantic
    checks degrade silently (don't crash, don't double-report)."""
    whole = "def f(\n    return 1\n    return 2\n"  # SyntaxError
    res = _verify_file(whole)
    # Syntax check fired (the real failure), semantic checks did NOT crash and
    # recorded checked=False (parse failed before they could analyze).
    assert any(f.validator == "syntax" for f in res.hard_failures)
    assert res.features.get("duplicate_definition_checked") is False
    assert res.features.get("unreachable_code_checked") is False


def test_rust_duplicate_degrades_when_grammar_missing(monkeypatch):
    """When the structural parser is unavailable for rust, the Rust duplicate
    check is a silent no-op (passes, checked=False) — never crashes."""
    from capybase.adapters import structural

    monkeypatch.setattr(structural, "is_available", lambda lang: False)
    whole = "impl C { fn n() {} fn n() {} }\n"
    res = _verify_file(whole, language="rust", path="src/c.rs")
    assert res.features.get("duplicate_definition_checked") is False
    assert [f for f in res.hard_failures if f.validator == "duplicate_definition"] == []


# ---------------------------------------------------------------------------
# dropped_entities: the quantitative per-side preservation signal.
# Used by the verifier critic (as prompt evidence) and the CEGIS retry feedback
# (as exact "reintroduce: function X" targets).
# ---------------------------------------------------------------------------


def test_dropped_entities_python_flags_missing_function():
    """A side that adds a function the resolution omits → that function is
    reported dropped, by (kind, name)."""
    from capybase.adapters.structural import dropped_entities

    base = "def main():\n    return 1\n"
    side = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    resolved = "def main():\n    return 1\n"  # helper absent
    out = dropped_entities(base, side, resolved, "python")
    assert out is not None
    assert [(e.kind, e.name) for e in out] == [("function", "helper")]


def test_dropped_entities_empty_when_nothing_added_or_all_preserved():
    """Nothing dropped when the side added nothing beyond base, OR the resolution
    preserves every added entity."""
    from capybase.adapters.structural import dropped_entities

    base = "def main():\n    return 1\n"
    side = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    # Side added nothing beyond base.
    assert dropped_entities(base, base, base, "python") == []
    # Resolution preserves helper.
    assert dropped_entities(base, side, side, "python") == []


def test_dropped_entities_recognizes_rename_not_a_drop():
    """A side entity that survives in the resolution under a RENAMED name is
    NOT dropped — a rename is a legitimate merge, not a loss. The analyzer pairs
    by body fingerprint across names, so 'helper'→'renamed_helper' is preserved.
    This closes the false-positive the name-only matcher produced (renamed entity
    read as dropped)."""
    from capybase.adapters.structural import dropped_entities

    base = "def main():\n    return 1\n"
    side = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    # Resolution renames helper (same body content, new name).
    resolved = "def main():\n    return 1\n\ndef renamed_helper():\n    return 2\n"
    out = dropped_entities(base, side, resolved, "python")
    assert out == [], out  # renamed → preserved, not dropped


def test_dropped_entities_still_flags_genuine_drop():
    """A side entity genuinely absent from the resolution (no rename, no
    same-name match) STILL flags — rename-awareness only suppresses recognized
    renames, not real drops."""
    from capybase.adapters.structural import dropped_entities

    base = "def main():\n    return 1\n"
    side = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    resolved = "def main():\n    return 1\n"  # helper truly gone
    out = dropped_entities(base, side, resolved, "python")
    assert [(e.kind, e.name) for e in out] == [("function", "helper")]


def test_preservation_coverage_counts_rename_as_preserved():
    """Coverage is computed over entities a side ADDED beyond base. A rename
    counts as preserved (survives under a new name), so it neither lowers the
    ratio nor counts as dropped. A genuine drop still lowers coverage."""
    from capybase.adapters.structural import preservation_coverage

    base = "def main():\n    return 1\n"
    side = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    # Rename: helper survives as renamed_helper → fully preserved (ratio 1.0).
    renamed = "def main():\n    return 1\n\ndef renamed_helper():\n    return 2\n"
    cov = preservation_coverage(base, side, renamed, "python")
    assert cov is not None
    assert cov.ratio == 1.0, cov
    assert cov.dropped == []
    # Genuine drop → ratio 0.0.
    cov_drop = preservation_coverage(base, side, base, "python")
    assert cov_drop.ratio == 0.0, cov_drop


def test_match_entities_classifies_rename_and_same_name():
    """match_entities returns the per-source classification the analyzers build on:
    same_name for an exact (kind,name) match, renamed for a body-match across a
    different name, unmatched otherwise."""
    from capybase.adapters import structural
    from capybase.adapters.structural import (
        MATCH_SAME_NAME, MATCH_RENAMED, MATCH_UNMATCHED, match_entities,
    )

    sources = structural.enumerate_entities(
        "def kept():\n    return transform(data)\n"
        "def renamed_away():\n    return validate(token)\n"
        "def dropped():\n    return x\n", "python")
    # kept stays; renamed_away → renamed_to (same body); dropped has no counterpart.
    targets = structural.enumerate_entities(
        "def kept():\n    return transform(data)\n"
        "def renamed_to():\n    return validate(token)\n", "python")
    matches = {m.source.name: m for m in match_entities(sources, targets)}
    assert matches["kept"].kind == MATCH_SAME_NAME
    assert matches["renamed_away"].kind == MATCH_RENAMED
    assert matches["renamed_away"].target.name == "renamed_to"
    assert matches["dropped"].kind == MATCH_UNMATCHED
    assert matches["dropped"].target is None


@pytest.mark.skipif(
    not _rust_available(), reason="abstract parser unavailable for rust"
)
def test_dropped_entities_rust():
    from capybase.adapters.structural import dropped_entities

    out = dropped_entities("fn main(){}", "fn main(){}\nfn helper(){}", "fn main(){}", "rust")
    assert out is not None
    assert [(e.kind, e.name) for e in out] == [("function", "helper")]


def test_dropped_entities_degrades_when_grammar_missing(monkeypatch):
    """When the structural parser can't parse (parse returns None) → None
    (graceful; the critic falls back to its own qualitative verdict).
    dropped_entities degrades via enumerate_entities/_abstract_parse returning
    None, not via is_available (which the caller checks before invoking)."""
    from capybase.adapters import structural

    # The abstract parser is primary; a failed parse surfaces as None.
    monkeypatch.setattr(structural, "_abstract_parse", lambda src, lang: None)
    out = structural.dropped_entities("def a():pass", "def a():pass\ndef b():pass", "def a():pass", "python")
    assert out is None


# ---------------------------------------------------------------------------
# preservation_coverage: the quantitative per-side coverage ratio.
# ---------------------------------------------------------------------------


def test_preservation_coverage_ratio_math():
    """Side adds 2 entities; resolution keeps 1, drops 1 → ratio 0.5."""
    from capybase.adapters.structural import preservation_coverage

    base = "def main():\n    return 1\n"
    side = "def main():\n    return 1\n\ndef keep():\n    return 2\n\ndef drop():\n    return 3\n"
    resolved = "def main():\n    return 1\n\ndef keep():\n    return 2\n"
    cov = preservation_coverage(base, side, resolved, "python")
    assert cov is not None
    assert cov.added == 2
    assert cov.preserved == 1
    assert cov.ratio == 0.5
    assert [e.name for e in cov.dropped] == ["drop"]


def test_preservation_coverage_all_preserved_is_1():
    from capybase.adapters.structural import preservation_coverage

    side = "def main():\n    return 1\n\ndef a():\n    pass\n"
    cov = preservation_coverage("def main():\n    return 1\n", side, side, "python")
    assert cov.ratio == 1.0 and cov.preserved == 1


def test_preservation_coverage_nothing_added_is_1():
    """A side that added nothing beyond base → ratio 1.0 (nothing to drop)."""
    from capybase.adapters.structural import preservation_coverage

    base = "def main():\n    return 1\n"
    cov = preservation_coverage(base, base, base, "python")
    assert cov.added == 0 and cov.ratio == 1.0


# ---------------------------------------------------------------------------
# IntentCoverageValidator (always-on, warning severity, ratio-gated).
# ---------------------------------------------------------------------------


def _coverage_unit(*, replayed=None):
    """A unit where the replayed side adds 2 functions and the candidate may drop them.

    RR57-48: the inert ``resolved`` param is gone — the unit's shape
    never read it (the candidate carries the resolved text)."""
    base = "def main():\n    return 1\n"
    rep = replayed or "def main():\n    return 1\n\ndef keep():\n    return 2\n\ndef drop():\n    return 3\n"
    from capybase.conflict_model import ConflictSide, ConflictUnit

    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=base),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", marker_span=(1, 5),
    )


def _coverage_result(resolved, *, floor=0.5, replayed=None):
    from capybase.verification import IntentCoverageValidator, ValidationConfig, VerificationContext
    from capybase.conflict_model import CandidateResolution

    ctx = VerificationContext(
        unit=_coverage_unit(replayed=replayed),
        candidate=CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m", prompt_version="v",
            resolved_text=resolved,
        ),
        config=ValidationConfig(min_preservation_ratio=floor),
    )
    return IntentCoverageValidator().verify(ctx)


def test_intent_coverage_warns_below_floor():
    """Drops both added functions (ratio 0.0 < 0.5) → warning, coverage failed."""
    res = _coverage_result("def main():\n    return 1\n")  # drops keep + drop
    assert not res.passed
    assert res.severity == "warning"
    assert res.features["intent_coverage_checked"] is True
    assert res.features["intent_coverage_failed"] is True
    assert res.features["replayed_preservation_ratio"] == 0.0
    assert "keep" in res.message and "drop" in res.message


def test_intent_coverage_passes_at_or_above_floor():
    """Keeps 1 of 2 (ratio 0.5 == floor) → passes (not strictly below)."""
    res = _coverage_result("def main():\n    return 1\n\ndef keep():\n    return 2\n")
    assert res.passed
    assert res.features["replayed_preservation_ratio"] == 0.5


def test_intent_coverage_passes_when_nothing_added():
    """A side that added no structural entities → coverage undefined → pass."""
    from capybase.conflict_model import ConflictSide
    res = _coverage_result("def main():\n    return 1\n", replayed="def main():\n    return 1\n")
    assert res.passed
    # No entities added → the validator doesn't trip (token-set backstop owns that case).


def test_intent_coverage_disabled_when_floor_zero():
    """min_preservation_ratio=0.0 → the validator is a no-op pass."""
    res = _coverage_result("def main():\n    return 1\n", floor=0.0)
    assert res.passed
    assert res.features["intent_coverage_checked"] is False


# ---------------------------------------------------------------------------
# Unattributed Code Sentinel: the spurious-addition guard.
# Inverse of dropped_entities — flags merge units present in NEITHER side.
# ---------------------------------------------------------------------------


def test_unattributed_entities_flags_spurious_unit():
    """A merge that adds a function in NO side → that unit is unattributed."""
    from capybase.adapters.structural import unattributed_entities

    base = "def main():\n    return 1\n"
    cur = "def main():\n    return 1\n"
    rep = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    # Merge introduces ghost() — present in none of base/cur/rep.
    resolved = "def main():\n    return 1\n\ndef helper():\n    return 2\n\ndef ghost():\n    return 3\n"
    out = unattributed_entities(base, cur, rep, resolved, "python")
    assert out is not None
    assert [e.name for e in out] == ["ghost"]


def test_unattributed_entities_empty_when_all_attributed():
    """Every resolved unit derives from (or matches the name of) a side → empty."""
    from capybase.adapters.structural import unattributed_entities

    base = "def main():\n    return 1\n"
    rep = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    out = unattributed_entities(base, base, rep, rep, "python")
    assert out == []


def test_unattributed_entities_recognizes_legitimate_rename():
    """A rename (new name not in any side, but body-matching a side entity) is
    ATTRIBUTED, not flagged — a recognized rename is a legitimate merge, not a
    hallucination. Only a unit whose name AND body are both novel flags. This
    reduces false positives when the model legitimately renames to reconcile."""
    from capybase.adapters.structural import unattributed_entities

    base = "def main():\n    return 1\n"
    rep = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    # Merge renames helper → renamed_helper (new name, same body content).
    resolved = "def main():\n    return 1\n\ndef renamed_helper():\n    return 2\n"
    out = unattributed_entities(base, base, rep, resolved, "python")
    assert out is not None
    # The rename is attributed (body-matches helper) → does NOT flag.
    assert out == []


def test_unattributed_entities_flags_genuinely_novel_unit():
    """A resolved unit whose name AND body are both novel (no counterpart in any
    side) STILL flags — the spurious-addition guard is preserved. Rename-awareness
    only suppresses recognized renames, not genuine hallucinations."""
    from capybase.adapters.structural import unattributed_entities

    base = "def main():\n    return 1\n"
    rep = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    # Merge invents ghost — name novel, body novel (no side has 'return 3').
    resolved = "def main():\n    return 1\n\ndef helper():\n    return 2\n\ndef ghost():\n    return 3\n"
    out = unattributed_entities(base, base, rep, resolved, "python")
    assert out is not None
    assert [e.name for e in out] == ["ghost"]


def test_unattributed_entities_degrades_when_grammar_missing(monkeypatch):
    from capybase.adapters import structural

    # The abstract parser is primary; a failed parse surfaces as None.
    monkeypatch.setattr(structural, "_abstract_parse", lambda src, lang: None)
    out = structural.unattributed_entities(
        "def a():pass", "def a():pass", "def a():pass", "def a():pass\ndef b():pass", "python"
    )
    assert out is None


def _unattributed_unit(resolved):
    """A unit where the replayed side adds helper(); the candidate may add a ghost."""
    from capybase.conflict_model import ConflictSide, ConflictUnit

    base = "def main():\n    return 1\n"
    rep = "def main():\n    return 1\n\ndef helper():\n    return 2\n"
    return ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=base),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=base),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text="", marker_span=(1, 5),
    )


def _unattributed_result(resolved):
    from capybase.verification import (
        UnattributedCodeValidator, ValidationConfig, VerificationContext,
    )
    from capybase.conflict_model import CandidateResolution

    ctx = VerificationContext(
        unit=_unattributed_unit(resolved),
        candidate=CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m", prompt_version="v",
            resolved_text=resolved,
        ),
        config=ValidationConfig(),
    )
    return UnattributedCodeValidator().verify(ctx)


def test_unattributed_validator_warns_on_spurious_unit():
    """A merge with a ghost() in no side → warning, count 1."""
    res = _unattributed_result(
        "def main():\n    return 1\n\ndef helper():\n    return 2\n\ndef ghost():\n    return 3\n"
    )
    assert not res.passed
    assert res.severity == "warning"
    assert res.features["unattributed_code_count"] == 1
    assert "ghost" in res.message


def test_unattributed_validator_passes_when_all_attributed():
    res = _unattributed_result("def main():\n    return 1\n\ndef helper():\n    return 2\n")
    assert res.passed
    assert res.features["unattributed_code_count"] == 0


# ---------------------------------------------------------------------------
# Baseline-aware duplicate definitions (live-eval defect: 5 Python cases with
# sim=1.00 rejected because the oracle ITSELF has "duplicate" assignments that
# are legitimate real-world code patterns — config overrides, matplotlib fig
# reassignment, etc. The check must only flag NEW duplicates the merge
# introduces, not pre-existing ones in the baseline.)
# ---------------------------------------------------------------------------


def test_duplicate_definition_not_flagged_if_in_baseline():
    """A duplicate that already existed in the base file (pre-conflict) must NOT
    be flagged — it's a pre-existing pattern, not a merge defect. The check must
    be baseline-aware (no-worse-than-before), the same principle the syntax
    diagnostic-delta uses."""
    # The original (pre-conflict) file has a legitimate reassignment.
    original = (
        "mode = 'full'\n"
        "mode = 'partial'\n"
        "<<<<<<< H\nx = 1\n=======\nx = 2\n>>>>>>> b\n"
    )
    # The resolved file keeps the legitimate reassignment + resolves the conflict.
    resolved = (
        "mode = 'full'\n"
        "mode = 'partial'\n"
        "x = 2\n"
    )
    res = _engine().verify_file("app.py", "python", original, [(None, resolved)])
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert dup == [], (
        f"pre-existing duplicate (in baseline) wrongly flagged: "
        f"{[f.message for f in dup]}"
    )


def test_duplicate_definition_variable_is_warning_not_error():
    """A duplicate VARIABLE (reassignment) is severity WARNING, not ERROR — it's
    legal Python. Only FUNCTION/CLASS duplicates are ERROR (the genuine 'both
    sides concatenated' merge defect). This prevents false-positive rejections
    on real-world code with config overrides (5 live-eval cases, sim=1.00).
    RR39-03 moved-law carry: the demotion now actually routes — the
    finding rode hard_failures with severity="warning" while
    `passed = len(hard) == 0` rejected the legal shape."""
    whole = "fig = plt.figure()\nfig = plt.figure()\n"
    res = _verify_file(whole)
    assert res.passed, "the legal reassignment shape must not be rejected"
    dup = [w for w in res.warnings if w.validator == "duplicate_definition"]
    assert len(dup) == 1
    assert res.features.get("warning_count") == 1


def test_duplicate_definition_function_is_error():
    """Regression guard: a duplicate FUNCTION is still severity ERROR — the
    genuine merge defect (both sides concatenated the same function)."""
    whole = "def foo():\n    return 1\n\ndef foo():\n    return 2\n"
    res = _verify_file(whole)
    dup = [f for f in res.hard_failures if f.validator == "duplicate_definition"]
    assert len(dup) == 1
    assert dup[0].severity == "error"



# ---------------------------------------------------------------------------
# where the compiler judges the file, the compiler is the authority on
# redefinition (fmt-history-0005: overloads, a template and its
# specialization and gtest macro rows were filed as duplicates of themselves)
# ---------------------------------------------------------------------------

#: legal C++: two overloads of one name
_OVERLOADS = ("int wrap(int a) { return a; }\n"
              "double wrap(double a) { return a; }\n")
#: a redefinition, in any C
_REDEFINED = ("int compute(int n) { return n + 1; }\n"
              "int compute(int n) { return n + 2; }\n")


def _findings(whole, language, features, **kw):
    """The check alone, as the gate's tail runs it: its findings by severity."""
    hard = []
    _engine()._run_duplicate_definition_check(
        "f.c", language, whole, hard, features, **kw)
    return [f.severity for f in hard]


def _compiled(tmp_path, monkeypatch, text, *, language, flag, suffix):
    """The whole-file gate over ``text`` with a compile-database entry for
    the file, as a cmake project gives one: the compile stage judges."""
    import json
    import shutil
    from capybase import verification as V

    if shutil.which("gcc") is None:
        pytest.skip("gcc not installed")
    monkeypatch.setattr(V, "_COMPILE_COMMANDS_CACHE", {})
    (tmp_path / "src").mkdir(exist_ok=True)
    (tmp_path / "src" / f"f.{suffix}").write_text(text)
    (tmp_path / "compile_commands.json").write_text(json.dumps([
        {"file": f"src/f.{suffix}",
         "command": f"gcc -x {flag} -c src/f.{suffix}",
         "directory": str(tmp_path)}]))
    return _engine().verify_file(
        f"src/f.{suffix}", language, "", [((0, 0), text)],
        whole_text=text, repo_root=str(tmp_path))


def test_where_the_compiler_passed_the_file_the_finder_is_advisory(
        tmp_path, monkeypatch):
    """Two overloads are one name to the finder and two functions to the
    compiler. The compile stage passed the file: the finding is recorded
    as a warning and is not the file's failure."""
    if not _cc_available():
        pytest.skip("the C++ parser is not available")
    res = _compiled(tmp_path, monkeypatch, _OVERLOADS, language="cpp",
                    flag="c++", suffix="cc")
    assert (res.features["syntax_tool"],
            res.features["syntax_passed"]) == ("compile_commands", True)
    assert res.passed, [f.message for f in res.hard_failures]
    assert _dup_failures(res) == []
    advisory = [w for w in res.warnings
                if w.validator == "duplicate_definition"]
    assert len(advisory) == 1 and advisory[0].detail["name"] == "wrap"


def test_where_the_compiler_failed_the_file_its_own_line_is_the_failure(
        tmp_path, monkeypatch):
    """A real redefinition: the compiler names it, the file fails on that
    line, and the finder's copy of the finding is not filed beside it as a
    second error for the repair to be shown."""
    if not _cc_available():
        pytest.skip("the C++ parser is not available")
    res = _compiled(tmp_path, monkeypatch, _REDEFINED, language="c",
                    flag="c", suffix="c")
    assert res.features["syntax_passed"] is False
    assert not res.passed
    compiler = [f for f in res.hard_failures if f.validator == "syntax"]
    assert compiler and "redefinition" in compiler[0].message
    assert _dup_failures(res) == []
    assert [w.detail["name"] for w in res.warnings
            if w.validator == "duplicate_definition"] == ["compute"]


def test_a_verdict_the_compile_stage_never_gave_leaves_the_finding_an_error():
    """No compile stage ran — no tool, no entry for the file — or it ran and
    could not say (the unknown contract takes the verdict away): the finder
    is then the file's only judge, and its finding fails the file."""
    if not _cc_available():
        pytest.skip("the C++ parser is not available")
    assert _findings(_REDEFINED, "c", {}) == ["error"]
    assert _findings(_REDEFINED, "c", {"syntax_checked": True}) == ["error"]


def test_python_keeps_the_error_whatever_its_syntax_stage_said():
    assert _findings("def f():\n    return 1\n\n\ndef f():\n    return 2\n",
                     "python", {"syntax_checked": True,
                                "syntax_passed": True}) == ["error"]


# ---------------------------------------------------------------------------
# a side's own file is a baseline
# ---------------------------------------------------------------------------

_MARKED = ("int base(void) { return 0; }\n"
           "<<<<<<< CURRENT\n=======\n>>>>>>> REPLAYED\n")


def test_a_name_a_side_already_carried_is_not_introduced_by_the_merge():
    """Both sides' files carry the two overloads; so does the merge. The
    base with its regions blanked carries none, and the merge was filed as
    introducing them. What a side carried before the merge is not the
    merge's doing."""
    if not _cc_available():
        pytest.skip("the C++ parser is not available")
    current = _OVERLOADS + "int feature_cur(void) { return 1; }\n"
    replayed = _OVERLOADS + "int feature_rep(void) { return 2; }\n"
    merged = (_OVERLOADS + "int feature_cur(void) { return 1; }\n"
              "int feature_rep(void) { return 2; }\n")
    assert _findings(merged, "cpp", {}, original=_MARKED,
                     sides=[current, replayed]) == []
    # without the sides on record the blanked base is the only baseline
    assert _findings(merged, "cpp", {}, original=_MARKED) == ["error"]


def test_a_name_the_merge_doubled_is_flagged_whatever_the_sides_carry():
    """Control: each side defines the name once and the merge keeps both —
    the shape the finder exists for. No side carries it twice."""
    if not _cc_available():
        pytest.skip("the C++ parser is not available")
    current = "int calc(void) { return 1; }\n"
    replayed = "int calc(void) { return 2; }\n"
    merged = current + replayed
    assert _findings(merged, "c", {}, original=_MARKED,
                     sides=[current, replayed]) == ["error"]
