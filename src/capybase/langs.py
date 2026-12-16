"""Language-family predicates — the ONE source for cross-language membership.

The C-family test ``language in ("c", "cpp", "c++")`` was re-spelled at 26
sites across ``src/`` (with ``("cpp", "c++)`` variants); a future alias
(e.g. "objective-c") or spelling change would silently diverge per-site.
These predicates keep EXACT tuple-match semantics — no case folding — so
the consolidation is behavior-identical (s27-extend-22).
"""

from __future__ import annotations

_C_FAMILY = ("c", "cpp", "c++")
_CPP = ("cpp", "c++")


def is_c_family(language: str | None) -> bool:
    """C-family languages: c, cpp, c++ (all spellings).

    RR26-09: canonical resolution — "C", "CPP", and "c++" read
    their canonical forms instead of failing verbatim membership."""
    return canonical_language(language) in _C_FAMILY


def is_cpp(language: str | None) -> bool:
    """The C++ spellings specifically (file-suffix / compiler selection)."""
    return canonical_language(language) in _CPP


#: Languages with STRUCTURAL-PARSE tooling (tree-sitter/ast-backed checks:
#: preservation coverage, symbol-declaration lookup, cross-file slicing).
#: Six sites gated on this set re-spelled; one source now (s27-extend-25).
STRUCTURAL_LANGUAGES = ("python", "rust")


def has_structural_tooling(language: str | None) -> bool:
    """Whether the structural-parse backed checks apply to this language.

    RR26-09: canonical resolution — "py"/"rs" (the file-suffix
    aliases) and capitalized names read their canonical forms;
    the raw membership check bypassed the structural gates for
    exactly the spellings file-derived inputs carry."""
    return canonical_language(language) in STRUCTURAL_LANGUAGES


#: Languages the language-structural gates cover (brace balance, the parse
#: sanity checks). Their file suffixes, read from the language catalog, are
#: what ``verification.structural_gate_applies`` admits. The catalog also
#: parses ruby, csharp, kotlin, swift, scala and dart as brace or
#: indentation families for the generic parser — they are not supported
#: languages, and no structural gate covers them.
STRUCTURAL_GATE_LANGUAGES = (
    "python", "rust", "javascript", "typescript", "go", "java", "c", "cpp",
)


#: Languages where the literal repair uses MASKED parity (the language-aware
#: masker handles quote-in-char-literal / apostrophe-in-comment correctly).
#: Same value as DUPLICATE_CHECK_LANGUAGES today but they evolve for
#: different reasons (lexer support vs parser availability) — kept separate
#: and named at the source so a future addition lands in the right set.
LITERAL_MASK_LANGUAGES = ("c", "cpp", "c++", "rust", "python")

#: Languages covered by the whole-file duplicate-definition check
#: (stdlib ast for python, the abstract parser for the rest).
DUPLICATE_CHECK_LANGUAGES = ("rust", "python", "c", "cpp", "c++")


#: ---------------------------------------------------------------------------
#: Canonical alias resolution (reuse-design stage 1): ONE map, derived
#: maintenance — every "py"/"rs"/"js"/"ts"... spelling resolves through
#: here. The four re-spelled sites (the jury allowlist gate, the comment
#: masker's language set, the resolver's code-language list, the
#: orchestrator's rust/rs pair) previously drifted independently.
CANONICAL_ALIASES: dict[str, str] = {
    "py": "python",
    "rs": "rust",
    "js": "javascript",
    "jsx": "javascript",
    "ts": "typescript",
    "tsx": "typescript",
    "golang": "go",
    "cs": "csharp",
    "c++": "cpp",
    "cc": "cpp",     # RR26-09: the standard .cc source suffix
    "hs": "haskell",
    "yml": "yaml",
}


def canonical_language(value: str | None) -> str:
    """Resolve one language spelling to its canonical form.

    Empty/None → "" (callers treat as unknown). Case-insensitive; unknown
    spellings pass through unchanged (never guessed).
    """
    v = (value or "").strip().lower()
    return CANONICAL_ALIASES.get(v, v)


def any_of(*spellings: str) -> frozenset[str]:
    """Build a language-set literal from canonical names PLUS their aliases.

    Replaces hand-maintained ``{"rust", "rs", ...}`` sets: the set is
    derived, so adding an alias in CANONICAL_ALIASES updates every set
    built through this helper.
    """
    out: set[str] = set()
    for s in spellings:
        # RR26-09: the RAW spelling rides SANITIZED — a padded
        # " rust " polluted the set beside its normalized twins
        s = (s or "").strip().lower()
        c = canonical_language(s)
        out.add(c)
        out.add(s)
        out.update(a for a, canon in CANONICAL_ALIASES.items() if canon == c)
    return frozenset(out)


#: ---------------------------------------------------------------------------
#: SafetyClass (reuse-design stage 1): reproducibility ≠ correctness.
#: "Deterministic" conflated four very different safety properties —
#: the acceptance policy's tier A said "deterministic resolution" while
#: SBCR (a reproducible SEARCH) and exact reuse (true algebra) both
#: carried the label. The class names the mechanism's exactness.
from enum import Enum


class SafetyClass(Enum):
    EXACT = "exact"            # D0: no semantic choice after sound equality
    STRUCTURAL = "structural"  # D1: source transplanted under structural preconditions
    POLICY = "policy"          # D2: a fixed policy chose among valid options
    HEURISTIC = "heuristic"    # D3: reproducible search proposes a likely answer


#: Provenance-prefix → safety class. The deterministic beam's provenance
#: strings map onto D-classes; plain_llm/mixed are None (evidence-graded,
#: not class-graded — the acceptance tiers already handle them).
#: RR57-39: keyed STRICTLY from PROVENANCE_VALUES (every key a
#: registered value — a never-stamped key here graded stamps is_valid
#: would reject); the deterministic-prefixed legacy spellings
#: (deterministic_side_pick rides prompt_version, never provenance)
#: classify through the RR19-55 least-privilege fall-through.
_PROVENANCE_SAFETY: dict[str, SafetyClass] = {
    # D0 — exact algebra
    "exact_history_reuse": SafetyClass.EXACT,
    "exact_reuse": SafetyClass.EXACT,   # RR27-07: the external-profile
    #                                   # stamp (see the block comment)
    # RR19-55/RR27-07: exact reuse's spellings are D0 (an externally-
    # configured profile's stamp declassified to model-assisted when
    # unmapped). RR57-39: the fixture-only spellings
    # (deterministic_exact, deterministic_exact_reuse — no producer in
    # src/) left the registration surfaces with the dead values; the
    # fixtures stamp exact_history_reuse. The BARE spelling stays as
    # the one documented EXTERNAL-PROFILE exception (RR27-07's pinned
    # law: an externally-configured profile stamps it; not a
    # registered value, classified anyway — declassifying it to None
    # handed exact reuse to the model-assisted tiers).
    # D1 — structure-preserving transplants
    "deterministic_structural": SafetyClass.STRUCTURAL,
    "block_capture": SafetyClass.STRUCTURAL,
    # D2 — policy choices (census-validated fixed policies among valid
    # options; s27-71: the produced mechanism strings were riding the
    # unlisted-deterministic STRUCTURAL default, contradicting the class
    # table's own doctrine — seeds/unions pick by POLICY, not transplant)
    "deterministic_near_one_sided": SafetyClass.POLICY,
    "deterministic_docs_union": SafetyClass.POLICY,
    "deterministic_list_union": SafetyClass.POLICY,
    # Two halves one closing run completes: a fixed policy orders valid
    # options (the current half leads), as its union siblings do.
    "deterministic_framed_union": SafetyClass.POLICY,
    "deterministic_empty_side": SafetyClass.POLICY,
    "deterministic_deletion_respect_prune": SafetyClass.POLICY,
    "deterministic_source_current_only": SafetyClass.POLICY,
    "deterministic_source_replayed_only": SafetyClass.POLICY,
    # s27-73: the _PROV_MAP family (source-side portfolio variants) — the
    # sixth pass's drift test could not see dict-valued provenance writers
    # and these four rode the STRUCTURAL default against the family's
    # POLICY classification.
    "deterministic_source_cur_rep": SafetyClass.POLICY,
    "deterministic_source_rep_cur": SafetyClass.POLICY,
    "deterministic_source_shared": SafetyClass.POLICY,
    "deterministic_source_union": SafetyClass.POLICY,
    # the f-string template family resolves to concrete keys at runtime
    # (…{side}… → current/replayed; the matcher accepts exact keys only,
    # so each concrete form is listed)
    "deterministic_source_current_only_stage": SafetyClass.POLICY,
    "deterministic_source_replayed_only_stage": SafetyClass.POLICY,
    "deterministic_source_current_only_fallback": SafetyClass.POLICY,
    "deterministic_source_replayed_only_fallback": SafetyClass.POLICY,
    "deterministic_wholesale_floor_current": SafetyClass.POLICY,
    "deterministic_wholesale_floor_replayed": SafetyClass.POLICY,
    # S30-42: the both-rewrite adjudication flip — the other pristine
    # side substituted whole-file after a >= 0.70 adjudication and a
    # passing whole-file verify (a policy-grade deterministic take).
    "deterministic_side_flip_adjudicated": SafetyClass.POLICY,
    # M12-6: the decomposed resolve's assembly — model-merged
    # components, deterministically reassembled; the whole-file
    # verify gates it.
    "model_decomposed": SafetyClass.POLICY,
    # S30-47: the delete-vs-rewrite adjudication's two outcomes
    "deterministic_delete_adjudicated": SafetyClass.POLICY,
    "deterministic_replay_adjudicated": SafetyClass.POLICY,
    "test_gated_side": SafetyClass.POLICY,
    # S28-139: the model chooses the ORDER among valid arrangements of
    # verbatim side blocks — a policy choice, not a transplant.
    "ordered_splice": SafetyClass.POLICY,
    # D3 — reproducible search/repair (s27-71: the compiler-repair family
    # is acceptance's own textbook D3 example — the abstract keys below
    # never matched the produced deterministic_{gcc,cc}_fixit strings)
    "combination_search": SafetyClass.HEURISTIC,
    "deterministic_symbol_injection": SafetyClass.HEURISTIC,
    "deterministic_block_dedup": SafetyClass.HEURISTIC,
    # TRIAL-R85: the starvation pre-flight's skip-carrier (a gate's
    # synthetic empty candidate — never verified content).
    "starvation_preflight": SafetyClass.HEURISTIC,
    "deterministic_decl_signature_repair": SafetyClass.HEURISTIC,
    "deterministic_parameter_coherence": SafetyClass.HEURISTIC,
    # TRIAL-R57 IC-DECLDEF-MISMATCH: the both-dead signature-tail
    # weave + the header-driven def alignment (the re-gate is the rail
    # for both — the HEURISTIC class, their coherence-repair family)
    "deterministic_signature_tail_weave": SafetyClass.HEURISTIC,
    "deterministic_decldef_alignment": SafetyClass.HEURISTIC,
    "deterministic_include_local_dedup": SafetyClass.HEURISTIC,
    # RR42-33: R2's use-statement dedup rode the unlisted HEURISTIC
    # fall-through — found by the source-enumerating coverage guard;
    # cataloged consciously with its dedup family (a deletion repair)
    "deterministic_brace_repair": SafetyClass.HEURISTIC,
    "deterministic_pystring_repair": SafetyClass.HEURISTIC,
    "deterministic_boundary_glue": SafetyClass.HEURISTIC,
    "deterministic_tree_absent_deletion": SafetyClass.POLICY,
    "deterministic_generated_file_side": SafetyClass.POLICY,
    "deterministic_preprocessor_repair": SafetyClass.HEURISTIC,
    "deterministic_unicode_ws_fold": SafetyClass.HEURISTIC,
    "deterministic_dead_code_repair": SafetyClass.HEURISTIC,
    # ^ RR15-47 follow-up: stamped since S28-133, classified never —
    # the repair family's D3 home, same doctrine as brace/pystring.
    "deterministic_storage_class_relocation": SafetyClass.HEURISTIC,
    "deterministic_gcc_fixit": SafetyClass.HEURISTIC,
    "deterministic_rename": SafetyClass.HEURISTIC,
    "deterministic_expected_token": SafetyClass.HEURISTIC,
    "deterministic_indented_block": SafetyClass.HEURISTIC,
    "deterministic_paren_closer": SafetyClass.HEURISTIC,
    "deterministic_hunk_substitution": SafetyClass.HEURISTIC,
    "deterministic_gate_pass_cache": SafetyClass.HEURISTIC,
    "deterministic_mismatch_closer": SafetyClass.HEURISTIC,
    "deterministic_string_close": SafetyClass.HEURISTIC,
    "deterministic_seam_delimiter": SafetyClass.HEURISTIC,
    "deterministic_triple_quote": SafetyClass.HEURISTIC,
    "deterministic_cc_repair": SafetyClass.HEURISTIC,
    "deterministic_dup_eradication": SafetyClass.HEURISTIC,
    "deterministic_side_consistency_repair": SafetyClass.HEURISTIC,
    "deterministic_alternation_collapse": SafetyClass.HEURISTIC,
    "deterministic_side_consensus_repair": SafetyClass.HEURISTIC,
    # A buffer repaired after its pairs were accepted — the verifier's
    # own coherence repair (beside parameter_coherence and brace_repair),
    # the import dedup (beside block_dedup and include_local_dedup) and
    # the whole-file loop's signature injection.
    "deterministic_coherence_repair": SafetyClass.HEURISTIC,
    "deterministic_import_dedup": SafetyClass.HEURISTIC,
    "deterministic_signature_injection": SafetyClass.HEURISTIC,
    "micro_patch_repair": SafetyClass.HEURISTIC,
    "llm_whole_file_region": SafetyClass.HEURISTIC,
}


def safety_class_for(provenance: str | None) -> SafetyClass | None:
    """The mechanism's D-class from its provenance string.

    Prefix-matched (provenances carry suffixes like ':sidepick-current');
    None for model/mixed provenances (the acceptance tiers grade those by
    evidence, not by class) — with three deliberate exceptions, all in
    LLM_PROVENANCES: micro_patch_repair and llm_whole_file_region grade
    HEURISTIC (conservative by design) and model_decomposed grades POLICY
    (the decomposed resolve's assembly, gated by the whole-file verify).
    Acceptance reads any provenance with a class as deterministic, so all
    three ride the deterministic evidence leg while
    provenance.step_mechanism still classes the stamp "llm"; the
    acceptance tier is B either way, so nothing rides on the split.
    """
    p = (provenance or "").strip().lower()
    if not p:
        return None

    def _class_of(key: str) -> "SafetyClass | None":
        for prefix, cls in _PROVENANCE_SAFETY.items():
            if (key == prefix
                    or key.startswith(prefix + ":")):
                return cls
        return None

    # s27-72 (sixth pass): repair rungs append "+"-suffixed pipeline stages
    # (deterministic_gcc_fixit+file_linker, ...+intent_coverage, ...) — a
    # cataloged COMPOSITE matches as a unit first, else each stage
    # classifies on its own. RR57-68: the composite's class is the
    # MIN-PRIVILEGE intersect of its classifiable stages — the old
    # first-match-wins let `exact_reuse+combination_search` ride its
    # FIRST component's D0 (and the D0/D1 confidence-floor exemption
    # with it) while the second stage is a D3 search; EXACT now
    # requires every stage exact. Stages that classify to None are
    # PIPELINE DECORATIONS (RR29-82: "+intent_coverage" is pipeline
    # provenance, not a new mechanism) — transparent: they add no
    # privilege and subtract none; a stamp with NO classifiable stage
    # falls through to the defaults below.
    full = _class_of(p)
    if full is not None:
        return full
    _RANK = {SafetyClass.EXACT: 0, SafetyClass.STRUCTURAL: 1,
             SafetyClass.POLICY: 2, SafetyClass.HEURISTIC: 3}
    stage_classes = [
        _class_of(part.strip()) for part in p.split("+")
        if part.strip()]
    classifiable = [c for c in stage_classes if c is not None]
    if classifiable:
        return max(classifiable, key=lambda c: _RANK[c])
    if p.startswith("deterministic"):
        # RR19-55: least privilege for unlisted mechanisms. The old
        # STRUCTURAL (D1) default fed Tier A AUTO-APPLY (acceptance:
        # safety in ("exact", "structural")) — an unvetted mechanism
        # outranked vetted policies, against the tier law's own words
        # ("'Deterministic' alone is NOT enough — a reproducible
        # heuristic is D3 and needs the evidence tiers"). HEURISTIC (D3)
        # keeps an unlisted deterministic mechanism class-graded, below
        # every cataloged tier, evidence-gated like its peers.
        return SafetyClass.HEURISTIC
    return None
