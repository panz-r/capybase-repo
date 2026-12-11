"""Architecture-guard tests (deterministic-layer structure; see
docs/deterministic-resolution.md — the post-candidate repair section).

These are the CI checks the design specifies — they prevent the
structural regressions the reuse work eliminated from creeping back:

1. The deterministic core (engine + model) contains NO language-name
   conditionals.
2. No NEW raw language allowlists appear outside the canonical sources
   (langs.py for predicates/sets; the catalog for names).
3. Every primitive's provenance maps to a SafetyClass (or is
   model-assisted).
4. The conformance contract: the engine produces the same decision
   shape through every codec (the cross-language algebra test).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"

#: The modules that must stay language-neutral (the deterministic core).
_LANGUAGE_NEUTRAL_MODULES = [
    "deterministic_model.py",
    "keyed_collection.py",
]

#: The canonical language-knowledge sources (predicates, sets, aliases).
_CANONICAL_LANGUAGE_SOURCES = {
    "langs.py",
    "language.py",
}

#: Pattern that looks like a raw language-name conditional.
_LANG_CONDITIONAL = re.compile(
    r'(?:if|elif|while|and|or|not)?\s*'
    r'(?:language|lang|unit\.language)\s*(?:==|!=|in|not in)\s*'
    r'["\'](?:python|rust|javascript|typescript|go|java|c|cpp|c\+\+|csharp)'
    r'["\']',
    re.IGNORECASE,
)

#: Pattern that looks like a raw language-set literal.
_LANG_SET = re.compile(
    r'(?:frozenset|set)?\s*\(\s*\{?\s*'
    r'["\'](?:python|rust|javascript|typescript|go|java|c|cpp|c\+\+|csharp)'
    r'["\']',
    re.IGNORECASE,
)


class TestDeterministicCoreIsLanguageNeutral:
    """The engine and model modules must not know language names."""

    @pytest.mark.parametrize("module", _LANGUAGE_NEUTRAL_MODULES)
    def test_no_language_conditionals(self, module):
        path = SRC / module
        if not path.exists():
            pytest.skip(f"{module} not present")
        source = path.read_text()
        for pat, desc in ((_LANG_CONDITIONAL, "language conditional"),
                          (_LANG_SET, "language set literal")):
            hits = pat.findall(source)
            assert not hits, (
                f"{module} contains {desc}: {hits[:3]} — "
                "the deterministic core must be language-neutral; "
                "language knowledge belongs in codecs")

    @pytest.mark.parametrize("module", _LANGUAGE_NEUTRAL_MODULES)
    def test_no_concrete_language_imports(self, module):
        """The core must not import concrete language modules."""
        path = SRC / module
        if not path.exists():
            pytest.skip(f"{module} not present")
        source = path.read_text()
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith(("from ", "import ")):
                # Check for concrete language references in imports
                for lang in ("rust", "python", "javascript", "typescript",
                             "cpp", "csharp", "golang"):
                    if f"languages.{lang}" in stripped or \
                       f".{lang}." in stripped:
                        pytest.fail(
                            f"{module} imports concrete language module: "
                            f"{stripped}")


class TestNoRawLanguageAllowlists:
    """New raw language allowlists must not appear outside canonical sources."""

    def test_core_modules_no_language_sets(self):
        """The deterministic core must use predicates, not name sets."""
        for module in _LANGUAGE_NEUTRAL_MODULES:
            path = SRC / module
            if not path.exists():
                continue
            source = path.read_text()
            hits = _LANG_SET.findall(source)
            assert not hits, (
                f"{module} contains a raw language set: {hits[:2]} — "
                "use langs.py predicates/sets instead")

    def test_langs_py_has_no_concrete_language_imports(self):
        """langs.py defines predicates; it must not import language modules."""
        source = (SRC / "langs.py").read_text()
        for line in source.splitlines():
            stripped = line.strip()
            if stripped.startswith(("from capybase", "import capybase")):
                if any(f".{lang}" in stripped for lang in
                       ("rust", "python", "javascript")):
                    pytest.fail(
                        f"langs.py imports {stripped} — it must be "
                        "self-contained (predicates + sets + aliases only)")


class TestProvenanceCoverage:
    """Every provenance the system produces maps to a SafetyClass or is
    model-assisted (None) — no unmapped deterministic labels."""

    @staticmethod
    def _minted_provenances() -> set[str]:
        """RR42-33: the provenances the codebase PRODUCES, enumerated from
        the source tree — the registered vocabulary plus every
        `provenance="..."` / `"provenance": "..."` deterministic literal
        (f-string families resolve to registered concrete forms)."""
        from capybase.provenance import PROVENANCE_VALUES
        minted = set(PROVENANCE_VALUES)
        pat = re.compile(
            r'(?:provenance\s*=\s*|"provenance"\s*:\s*)"([A-Za-z_]+)"')
        for f in SRC.rglob("*.py"):
            for lit in pat.findall(f.read_text(encoding="utf-8")):
                if lit.startswith("deterministic_") or lit in minted:
                    minted.add(lit)
        return minted

    @staticmethod
    def _unclassified(minted) -> set[str]:
        """The minted provenances with NO explicit classification: neither
        a key of the safety table nor an evidence-graded (model-assisted /
        human / mechanical-transport) mechanism. An unlisted
        deterministic stamp silently defaults to HEURISTIC through
        safety_class_for's RR19-55 fall-through — so `is not None` can
        never fail; explicit membership is the law."""
        from capybase.langs import _PROVENANCE_SAFETY
        from capybase.provenance import LLM_PROVENANCES
        evidence_graded = set(LLM_PROVENANCES) | {
            "manual", "patch_map_transport", "replay_planner"}
        return {p for p in minted
                if p not in _PROVENANCE_SAFETY and p not in evidence_graded}

    def test_known_provenances_mapped(self):
        from capybase.langs import SafetyClass, safety_class_for

        # RR42-33: the guard froze 13 names against 45+ minted literals —
        # a NEW provenance minted unmapped rode the HEURISTIC fall-through
        # with nothing going red. It now enumerates the source tree.
        minted = self._minted_provenances()
        assert len(minted) >= 60, len(minted)
        assert self._unclassified(minted) == set()
        for prov in minted:
            sc = safety_class_for(prov)
            assert sc is None or isinstance(sc, SafetyClass), prov
        # the guard is load-bearing: a planted unmapped stamp is reported
        assert self._unclassified({"deterministic_planted_rung"}) == {
            "deterministic_planted_rung"}
        # the frozen original sample stays mapped (the legacy spellings
        # beyond the registered vocabulary). RR57-39's strict rekey:
        # the deterministic-prefixed legacy spellings classify through
        # the RR19-55 least-privilege fall-through (HEURISTIC — still
        # mapped, never None); compiler_fixit — never stamped, not a
        # registered value, no deterministic prefix — is evidence-
        # graded (None) like its model siblings.
        known = [
            "exact_history_reuse",
            "deterministic_structural",
            "deterministic_side_pick",
            "deterministic_block_capture",
            "block_capture",
            "deterministic_near_one_sided",
            "combination_search",
            "deterministic_symbol_injection",
            "deterministic_brace_repair",
            "deterministic_preprocessor_repair",
            "deterministic_storage_class_relocation",
            "deterministic_fixit",
        ]
        for prov in known:
            sc = safety_class_for(prov)
            assert sc is not None, f"provenance {prov!r} unmapped"
            assert isinstance(sc, SafetyClass)

        # Model provenances → None (evidence-graded, not class-graded)
        for model_prov in ("plain_llm", "plain_llm+intent_coverage", "",
                           "compiler_fixit"):
            assert safety_class_for(model_prov) is None

    def test_rr19_55_unlisted_deterministic_defaults_least_privilege(self):
        """RR19-55 (fails pre-fix): the unlisted-deterministic default
        was STRUCTURAL (D1) — feeding Tier A AUTO-APPLY (acceptance:
        safety in ("exact", "structural")), so an unvetted mechanism
        outranked vetted policies, against the tier law's own words
        ("'Deterministic' alone is NOT enough — a reproducible heuristic
        is D3 and needs the evidence tiers"). The default is now
        HEURISTIC (D3): class-graded, below every cataloged tier,
        evidence-gated. The old pin froze the arithmetic without a
        design claim (the code comment called D1 'conservative' —
        incoherent with the hierarchy it sits in)."""
        from capybase.langs import SafetyClass, safety_class_for
        assert safety_class_for("deterministic_new_thing") == \
            SafetyClass.HEURISTIC
        # the cataloged entries keep their classes (the coverage guard
        # above pins the mapping; the bare cataloged prefix included)
        assert safety_class_for("deterministic_structural") == \
            SafetyClass.STRUCTURAL
        assert safety_class_for("exact_history_reuse") == SafetyClass.EXACT


class TestCrossLanguageAlgebra:
    """The conformance contract: the engine produces the same DECISION
    through different codecs for the same abstract situation.

    The design's cross-language algebra test: represent a situation once,
    instantiate it through multiple codecs, verify the merge decisions
    are identical even though the rendered text differs.
    """

    def _run(self, codec, text, obligations):
        from capybase.keyed_collection import merge_keyed_collection
        return merge_keyed_collection(codec, text, obligations,
                                      mechanism_id="conformance/v0")

    def test_additive_union_same_decision_different_codecs(self):
        """base {A}, current {A,B}, replayed {A,C} → include A,B,C —
        through both a manifest codec and an attribute codec."""
        # RR51-11 follow-through: the shadow files' test-local replicas
        # are DELETED (swapped for the production factories) — the
        # algebra tests ride the production codecs now too.
        from capybase.manifest_union import _manifest_codec
        from capybase.attribute_meta_union import _attribute_codec
        from capybase.import_union import _import_codec
        from capybase.change_accounting import BranchObligation

        def _ob(line):
            return BranchObligation(
                line=line, status="MISSING",
                side="replayed", operation="added", exclusive=False)

        # Manifest: array union (the codec's applicable shape)
        m_text = 'keywords = ["rust"]\n'
        m_ob = [_ob('keywords = ["async"]')]
        m_result = self._run(_manifest_codec(), m_text, m_ob)
        assert m_result.status.value == "applied"

        # Attribute: derive traits union
        a_text = "#[derive(Debug)]\nstruct S {}"
        a_ob = [_ob("#[derive(Clone)]")]
        a_result = self._run(_attribute_codec(), a_text, a_ob)
        assert a_result.status.value == "applied"

        # Import: use items union (group format — the codec's cleanest shape)
        i_text = "use std::collections::{HashMap};\nfn main(){}"
        i_ob = [_ob("use std::collections::HashSet;")]
        i_result = self._run(_import_codec(), i_text, i_ob)
        assert i_result.status.value == "applied"

        # All three: same decision (APPLIED), same outcome kind (PROPOSED)
        assert m_result.outcome == a_result.outcome == i_result.outcome
        assert all(r.outcome.name == "PROPOSED" for r in
                   (m_result, a_result, i_result))

    def test_idempotent_same_decision_all_codecs(self):
        """Already-present items → NOT_APPLICABLE / NOT_APPLICABLE everywhere."""
        # RR51-11 follow-through: the shadow files' test-local replicas
        # are DELETED (swapped for the production factories) — the
        # algebra tests ride the production codecs now too.
        from capybase.manifest_union import _manifest_codec
        from capybase.attribute_meta_union import _attribute_codec
        from capybase.change_accounting import BranchObligation
        from capybase.deterministic_model import PrimitiveStatus

        def _ob(line):
            return BranchObligation(
                line=line, status="MISSING",
                side="replayed", operation="added", exclusive=False)

        m = self._run(_manifest_codec(),
                      '[dependencies]\ntokio = "1"\nserde = "1"\n',
                      [_ob('serde = "1"')])
        a = self._run(_attribute_codec(),
                      "#[derive(Debug, Clone)]\nstruct S {}",
                      [_ob("#[derive(Clone)]")])

        assert m.status is PrimitiveStatus.NOT_APPLICABLE
        assert a.status is PrimitiveStatus.NOT_APPLICABLE

    def test_engine_never_raises_any_codec(self):
        """Every codec + None/empty input → graceful result, no exception."""
        from capybase.manifest_union import _manifest_codec
        from capybase.attribute_meta_union import _attribute_codec

        for codec in (_manifest_codec(), _attribute_codec()):
            result = self._run(codec, None, [])
            assert result is not None  # graceful, not a crash


def _call_positions(func_name: str, callees: set[str],
                    src: str | None = None) -> dict[str, list]:
    """RR42-34: (lineno, col) of every call to one of ``callees`` inside
    Orchestrator.<func_name> (or ``src``'s ``func_name``), read from the
    compiled AST — the ORDER of the real calls, never comment offsets."""
    import ast
    tree = ast.parse(src if src is not None else
                     (SRC / "orchestrator.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == func_name)
    out: dict[str, list] = {c: [] for c in callees}
    for node in ast.walk(fn):
        if isinstance(node, ast.Call):
            f = node.func
            name = (f.attr if isinstance(f, ast.Attribute)
                    else f.id if isinstance(f, ast.Name) else None)
            if name in out:
                out[name].append((node.lineno, node.col_offset))
    return out


def test_file_era_vote_precedes_the_phase1_fast_path():
    """S31-A2 (the S30-167b note's fix): the file-era vote's site sits
    BEFORE the Phase-1 fast path in the step loop — a fast-pathed file
    used to skip the vote entirely (no era_file_vote row, no
    _step_file_era entry, no era note, no era-aware promotion). The
    ordering IS the fix; this guard keeps it.

    RR42-34: the guard compared two COMMENT offsets (a moved call with
    the comments left in place stayed green; a reworded comment raised a
    loud false ValueError) and `count("era_file_vote") >= 1` could not
    fail. It now reads the compiled AST of _resolve_step: the vote CALL
    (_file_era_evidence) precedes EVERY Phase-1 fast-path call."""
    pos = _call_positions("_resolve_step", {
        "_file_era_evidence", "_try_generated_file_take",
        "_try_true_side_portfolio"})
    assert len(pos["_file_era_evidence"]) == 1, pos["_file_era_evidence"]
    vote = pos["_file_era_evidence"][0]
    fast = pos["_try_generated_file_take"] + pos["_try_true_side_portfolio"]
    assert fast, "the Phase-1 fast-path calls must exist in _resolve_step"
    assert all(vote < f for f in fast), (
        "the file-era vote must be computed before the Phase-1 fast path "
        f"pre-empts its site (S31-A2): vote at {vote}, fast path at {fast}")


def test_rr42_34_the_ordering_guard_reads_calls_not_comments():
    # load-bearing proof THROUGH the guard's own helper (the RR42 review:
    # this proof re-implemented the walk, so a broken _call_positions
    # stayed green here): a planted step whose vote CALL follows the
    # fast path — the comment that used to anchor the guard still first
    src = ("def _resolve_step(self):\n"
           "    # S30-161b: the file-era evidence, computed ONCE per path\n"
           "    self._try_generated_file_take(1)\n"
           "    _file_era_evidence(self.git)\n")
    pos = _call_positions(
        "_resolve_step", {"_file_era_evidence", "_try_generated_file_take"},
        src=src)
    assert pos["_try_generated_file_take"] == [(3, 4)]   # a method call
    assert pos["_file_era_evidence"] == [(4, 4)]         # a bare call
    vote = pos["_file_era_evidence"][0]
    assert not all(vote < f for f in pos["_try_generated_file_take"])


def test_s31_c3_micro_prompt_sites_consult_the_investigator():
    """S31-C3 (the registered WF oversized-path micro-prompt + the
    micro-CEGIS site): every hand-built code site gets the investigator
    consult — the file-level advisory brief via the S31-1 core's
    attach_brief_advisory, budget-guarded and droppable. The context
    merge (S30-217) and the resolver seat were already wired; these two
    were the registered remainder."""
    src = (SRC / "orchestrator.py").read_text()
    # three consult sites: the context merge (S30-217) + the two micro
    # prompts (S31-C3)
    assert src.count("attach_brief_advisory") >= 3
    # each micro site guards on the investigator's presence (inert law)
    assert src.count('getattr(self, "_m15_investigator", None) is not None') >= 3


def test_rr_f34_out_of_order_edits_record_true_spans():
    """RR-F-34: `fresh` arrives in OBLIGATION order; the scalar
    running_offset arithmetic is only correct for ascending application
    — an item located ABOVE a prior insertion recorded a span shifted
    backwards by the FULL cumulative offset, corrupting the transaction
    record (re-application spliced the wrong site or raised). The
    landed fix keeps the obligation order (the codecs are STATEFUL —
    a dry-run position probe would double-count) and maps running→
    original positions over the prior edits' original-coordinate
    spans: only edits entirely below a position shift it."""
    from capybase.keyed_collection import merge_keyed_collection
    from types import SimpleNamespace as NS

    class DescendingCodec:
        """Locates each item at a position INVERSE to its obligation
        order — the first obligation lands LAST in the file."""
        name = "descending"

        def applicable_obligations(self, obligations):
            return [getattr(o, "line", "") or str(o) for o in obligations]

        def already_present(self, text, item, context=""):
            return f"<{item.strip()}>" in text

        def try_edit(self, text, item, other_side_text):
            marker = f"<{item.strip()}>"
            anchor = f"ANCHOR_{item.strip()}"
            pos = text.find(anchor)
            if pos == -1:
                return None
            return pos, pos, marker + "\n"

        def local_validity(self, edited_text):
            return True

    text = ("head\nANCHOR_low\nmid\n"
            + "x" * 100 + "\nANCHOR_high\ntail\n")
    # obligation order: the HIGH-position item FIRST (the corruption
    # shape — running_offset from the high insert shifted the low one)
    obligations = [
        NS(line="high", status="MISSING", side="replayed",
           operation="added", exclusive=False),
        NS(line="low", status="MISSING", side="replayed",
           operation="added", exclusive=False),
    ]
    codec = DescendingCodec()
    res = merge_keyed_collection(codec, text, obligations,
                                 mechanism_id="rr34/v1")
    assert res.status.name == "APPLIED", res.certificate
    # the record's integrity: re-applying the recorded spans against the
    # ORIGINAL text reproduces the authoritative candidate (pre-fix the
    # low item's span was shifted back by the high item's shift —
    # apply() spliced the wrong site)
    tx = res.transaction
    reapplied, _ = tx.apply(text)
    assert reapplied == res.candidate, (
        "the transaction record must reproduce the candidate")
    assert "<low>" in res.candidate and "<high>" in res.candidate


def _shadowed_test_names(source: str) -> list[str]:
    """RR42-35: every test name defined twice in ONE scope — the module
    body or any class body (pytest collects only the last def; the
    collection prefix is ``test``, so ``testing_x`` counts too)."""
    import ast
    tree = ast.parse(source)
    scopes = [("", tree.body)] + [
        (f"{c.name}::", c.body) for c in ast.walk(tree)
        if isinstance(c, ast.ClassDef)]
    dups = []
    for prefix, body in scopes:
        seen: set[str] = set()
        for n in body:
            if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and n.name.startswith("test")):
                if n.name in seen:
                    dups.append(f"{prefix}{n.name}")
                seen.add(n.name)
    return dups


def test_rr42_35_no_test_module_shadows_a_test_name():
    """RR42-35: a `def test_x` defined twice in one scope shadows the
    first — pytest collects only the last, and the suite reports both as
    passing when one never runs (test_parsers lost its colon-form label
    test; the repo-wide sweep found test_upstream_check's verbatim
    duplicate too). The AST law, suite-wide — module bodies AND class
    bodies (the RR42 review: methods were outside the sweep)."""
    tests_dir = SRC.parent.parent / "tests"
    dups = [f"{f.name}::{d}"
            for f in sorted(tests_dir.glob("test_*.py"))
            for d in _shadowed_test_names(f.read_text(encoding="utf-8"))]
    assert dups == []
    # the sweep is load-bearing: both scopes flag a planted duplicate,
    # under pytest's real collection prefix (pyproject sets none: "test")
    planted = ("def test_a(): pass\ndef test_a(): pass\n"
               "def testing_x(): pass\ndef testing_x(): pass\n"
               "class TestK:\n    def test_m(self): pass\n"
               "    def test_m(self): pass\n"
               "    def helper(self): pass\n    def helper(self): pass\n")
    assert _shadowed_test_names(planted) == [
        "test_a", "testing_x", "TestK::test_m"]


def _syntax_warnings(source: str, name: str) -> list[str]:
    """The SyntaxWarnings compiling ``source`` raises — recorded, never
    deduplicated by the warnings registry."""
    import warnings
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        compile(source, name, "exec")
    return [f"{name}:{w.lineno}: {w.message}" for w in caught
            if issubclass(w.category, SyntaxWarning)]


def test_no_tracked_python_file_emits_a_syntax_warning():
    """Every tracked .py file compiles with ZERO SyntaxWarnings (the RR42
    review: tests/test_series_lineage.py's docstring carried an invalid
    `\\w` escape — a SyntaxError in a future Python, taking its whole
    module down). The class also covers `assert (x, "msg")` (always TRUE
    — the defused-assert family), `x is 1`, and a return inside
    `finally` (PEP 765)."""
    import shutil
    import subprocess
    repo = SRC.parent.parent
    if shutil.which("git") is None:
        pytest.skip("git not available")
    ls = subprocess.run(["git", "-C", str(repo), "ls-files", "-z", "*.py"],
                        capture_output=True)
    if ls.returncode != 0:
        pytest.skip("not a git work tree")
    hits = []
    for rel in ls.stdout.decode("utf-8", "surrogateescape").split("\0"):
        path = repo / rel
        if rel and path.is_file():        # a staged deletion is gone
            hits += _syntax_warnings(path.read_text(encoding="utf-8"), rel)
    assert hits == []
    # load-bearing: the detector flags the classes it names
    planted = 'x = "\\w"\nassert (x, "always true")\n'
    found = _syntax_warnings(planted, "planted.py")
    assert len(found) == 2 and "invalid escape" in found[0], found
    assert "always true" in found[1], found


def test_no_vestigial_true_and_gate_under_src():
    """No gate under ``src/`` opens on a ``True and`` constant.

    A switch purge that removed the flag left the ``True and`` constant
    opening the gate: it reads as a switch whose flag no longer exists
    anywhere, and the split-line form (``if (True`` ending the line, the
    ``and`` clauses on the next) hides from a one-line search of the
    full literal. The pin scans for the opening literal, which matches
    both the split and the one-line form.
    """
    hits = []
    for path in sorted(SRC.rglob("*.py")):
        for lineno, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1):
            if "if (True" in line:
                hits.append(f"{path.relative_to(SRC)}:{lineno}")
    assert hits == []
