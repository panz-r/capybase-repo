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
    "mechanism_repairs.py",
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
    """The engine + model + mechanism modules must not know language names."""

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

    def test_known_provenances_mapped(self):
        from capybase.langs import SafetyClass, safety_class_for

        # All the provenances that appear in the codebase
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
            "compiler_fixit",
        ]
        for prov in known:
            sc = safety_class_for(prov)
            assert sc is not None, f"provenance {prov!r} unmapped"
            assert isinstance(sc, SafetyClass)

        # Model provenances → None (evidence-graded, not class-graded)
        for model_prov in ("plain_llm", "plain_llm+intent_coverage", ""):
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
        from tests.test_manifest_shadow import ManifestArrayCodec
        from tests.test_attribute_shadow import AttributeCodec
        from tests.test_import_shadow import ImportCodec
        from capybase.change_accounting import BranchObligation

        def _ob(line):
            return BranchObligation(
                line=line, channel="directive", status="MISSING",
                side="replayed", operation="added", exclusive=False)

        # Manifest: array union (the codec's applicable shape)
        m_text = 'keywords = ["rust"]\n'
        m_ob = [_ob('keywords = ["async"]')]
        m_result = self._run(ManifestArrayCodec(), m_text, m_ob)
        assert m_result.status.value == "applied"

        # Attribute: derive traits union
        a_text = "#[derive(Debug)]\nstruct S {}"
        a_ob = [_ob("#[derive(Clone)]")]
        a_result = self._run(AttributeCodec(), a_text, a_ob)
        assert a_result.status.value == "applied"

        # Import: use items union (group format — the codec's cleanest shape)
        i_text = "use std::collections::{HashMap};\nfn main(){}"
        i_ob = [_ob("use std::collections::HashSet;")]
        i_result = self._run(ImportCodec(), i_text, i_ob)
        assert i_result.status.value == "applied"

        # All three: same decision (APPLIED), same outcome kind (PROPOSED)
        assert m_result.outcome == a_result.outcome == i_result.outcome
        assert all(r.outcome.name == "PROPOSED" for r in
                   (m_result, a_result, i_result))

    def test_idempotent_same_decision_all_codecs(self):
        """Already-present items → NOT_APPLICABLE / NOT_APPLICABLE everywhere."""
        from tests.test_manifest_shadow import ManifestArrayCodec
        from tests.test_attribute_shadow import AttributeCodec
        from tests.test_import_shadow import ImportCodec
        from capybase.change_accounting import BranchObligation
        from capybase.deterministic_model import PrimitiveStatus

        def _ob(line):
            return BranchObligation(
                line=line, channel="directive", status="MISSING",
                side="replayed", operation="added", exclusive=False)

        m = self._run(ManifestArrayCodec(),
                      '[dependencies]\ntokio = "1"\nserde = "1"\n',
                      [_ob('serde = "1"')])
        a = self._run(AttributeCodec(),
                      "#[derive(Debug, Clone)]\nstruct S {}",
                      [_ob("#[derive(Clone)]")])

        assert m.status is PrimitiveStatus.NOT_APPLICABLE
        assert a.status is PrimitiveStatus.NOT_APPLICABLE

    def test_engine_never_raises_any_codec(self):
        """Every codec + None/empty input → graceful result, no exception."""
        from tests.test_manifest_shadow import ManifestArrayCodec
        from tests.test_attribute_shadow import AttributeCodec

        for codec in (ManifestArrayCodec(), AttributeCodec()):
            result = self._run(codec, None, [])
            assert result is not None  # graceful, not a crash


def test_file_era_vote_precedes_the_phase1_fast_path():
    """S31-A2 (the S30-167b note's fix): the file-era vote's site sits
    BEFORE the Phase-1 fast path in the step loop — a fast-pathed file
    used to skip the vote entirely (no era_file_vote row, no
    _step_file_era entry, no era note, no era-aware promotion). The
    ordering IS the fix; this guard keeps it."""
    src = (SRC / "orchestrator.py").read_text()
    vote = src.index("S30-161b: the file-era evidence, computed ONCE per path")
    fast = src.index("# Phase-1 whole-file fast path (wholesale-rewrite files)")
    assert vote < fast, (
        "the file-era vote must be computed before the Phase-1 fast path "
        "pre-empts its site (S31-A2)")
    # and exactly one vote site in the step loop (no duplicate from the move)
    assert src.count("era_file_vote") >= 1
    assert src.count("S30-161b: the file-era evidence, computed ONCE") == 1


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
