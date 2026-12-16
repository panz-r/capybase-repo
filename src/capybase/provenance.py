"""Resolution provenance — the explicit "how was this resolved?" enum.

Replaces the fragile string-prefix inference in :func:`accept_report._via_label`,
which previously reverse-engineered the resolution mechanism from
``candidate.prompt_version`` / ``candidate.model_name`` prefixes (``structural.*``,
``sbcr*``, ``cegis_block_capture.v1``, …). That coupling hid the mechanism behind
convention and made it impossible to slice the experience corpus by mechanism for
quality metrics (#9) or to label the dry-run report (#10).

This module defines the stable string enum stamped on every
:class:`~capybase.conflict_model.CandidateResolution` at construction time. The
values are plain strings (not an :class:`enum.Enum`) to stay JSON-friendly and to
match the codebase's existing style for ``structural_resolver.Rule`` and
``policy_strictness.PolicyMode`` (both ``Literal`` unions of strings).

Values
------
``deterministic_structural``
    The structural resolver applied a provably-safe union/identity rule.
``combination_search``
    The SBCR search-based combination resolver won.
``block_capture``
    A modify/delete block-capture keep/delete decision was applied.
``exact_history_reuse``
    A prior accepted resolution was reused verbatim (exact-match, no LLM).
``history_augmented_llm``
    The LLM resolved it AND history context meaningfully augmented the prompt
    (history confidence above the re-stamp threshold, future touches present).
``plain_llm``
    The LLM resolved it without meaningful history augmentation.
``manual``
    A human provided the resolution via interactive/manual mode.

The empty string ``""`` is reserved for backward-compatibility with candidates
serialized before provenance existed; consumers fall back to the legacy
``prompt_version`` inference for it.
"""

from __future__ import annotations

from typing import Literal

# The complete set of provenance values. Add new mechanisms to
# PROVENANCE_VALUES (the display order); this Literal lists the same
# union (RR16-39: it had drifted to 12 of 56 — the freeze pin in
# test_provenance.py keeps the two surfaces identical from now on).
# ``""`` is intentionally excluded (it means "old data, infer the
# legacy way") — see :data:`LEGACY_PROVENANCE`.
ResolutionProvenance = Literal[
    "deterministic_structural",
    "deterministic_empty_side",
    "deterministic_docs_union",
    "deterministic_list_union",
    "deterministic_framed_union",
    "deterministic_deletion_respect_prune",
    "deterministic_dead_code_repair",
    "deterministic_brace_repair",
    "deterministic_pystring_repair",
    "deterministic_boundary_glue",
    "deterministic_tree_absent_deletion",
    "deterministic_generated_file_side",
    "deterministic_gcc_fixit",
    "deterministic_cc_repair",
    "deterministic_rename",
    "deterministic_expected_token",
    "deterministic_indented_block",
    "deterministic_paren_closer",
    "deterministic_hunk_substitution",
    "deterministic_gate_pass_cache",
    "deterministic_mismatch_closer",
    "deterministic_string_close",
    "deterministic_seam_delimiter",
    "deterministic_triple_quote",
    "deterministic_dup_eradication",
    "deterministic_coherence_repair",
    "deterministic_import_dedup",
    "deterministic_signature_injection",
    "deterministic_side_consistency_repair",
    "deterministic_alternation_collapse",
    "deterministic_side_consensus_repair",
    "deterministic_preprocessor_repair",
    "deterministic_unicode_ws_fold",
    "deterministic_symbol_injection",
    "deterministic_block_dedup",
    "deterministic_decl_signature_repair",
    "deterministic_signature_tail_weave",
    "deterministic_decldef_alignment",
    "deterministic_parameter_coherence",
    "deterministic_include_local_dedup",
    "deterministic_source_current_only",
    "deterministic_source_replayed_only",
    "deterministic_source_current_only_stage",
    "deterministic_source_replayed_only_stage",
    "deterministic_source_current_only_fallback",
    "deterministic_source_replayed_only_fallback",
    "deterministic_storage_class_relocation",
    "deterministic_near_one_sided",
    "deterministic_wholesale_floor_current",
    "deterministic_wholesale_floor_replayed",
    "deterministic_side_flip_adjudicated",
    "model_merge_adjudicated",
    "model_decomposed",
    "model_context_merge",
    "model_side_take_reopen",
    "model_composition_reopen",
    "model_arity_repair",
    "deterministic_delete_adjudicated",
    "deterministic_replay_adjudicated",
    "deterministic_source_cur_rep",
    "deterministic_source_rep_cur",
    "deterministic_source_shared",
    "deterministic_source_union",
    "exact_history_reuse",
    "combination_search",
    "test_gated_side",
    "block_capture",
    "ordered_splice",
    "history_augmented_llm",
    "plain_llm",
    "starvation_preflight",
    "micro_patch_repair",
    "llm_whole_file_region",
    "manual",
    "patch_map_transport",
    "replay_planner",
]

#: All valid provenance values, in display order. Used by metrics (#9) to emit a
#: stable table and by the dry-run report (#10).
PROVENANCE_VALUES: tuple[str, ...] = (
    "deterministic_structural",
    "deterministic_empty_side",
    "deterministic_docs_union",
    "deterministic_list_union",
    "deterministic_framed_union",
    "deterministic_deletion_respect_prune",
    "deterministic_dead_code_repair",
    "deterministic_brace_repair",
    "deterministic_pystring_repair",
    "deterministic_boundary_glue",
    "deterministic_tree_absent_deletion",
    "deterministic_generated_file_side",
    "deterministic_gcc_fixit",
    "deterministic_cc_repair",
    "deterministic_rename",
    "deterministic_expected_token",
    "deterministic_indented_block",
    "deterministic_paren_closer",
    "deterministic_hunk_substitution",
    "deterministic_gate_pass_cache",
    "deterministic_mismatch_closer",
    "deterministic_string_close",
    "deterministic_seam_delimiter",
    "deterministic_triple_quote",
    "deterministic_dup_eradication",
    "deterministic_coherence_repair",
    "deterministic_import_dedup",
    "deterministic_signature_injection",
    "deterministic_side_consistency_repair",
    "deterministic_alternation_collapse",
    "deterministic_side_consensus_repair",
    "deterministic_preprocessor_repair",
    "deterministic_unicode_ws_fold",
    "deterministic_symbol_injection",
    "deterministic_block_dedup",
    "deterministic_decl_signature_repair",
    "deterministic_signature_tail_weave",
    "deterministic_decldef_alignment",
    "deterministic_parameter_coherence",
    "deterministic_include_local_dedup",
    "deterministic_source_current_only",
    "deterministic_source_replayed_only",
    "deterministic_source_current_only_stage",
    "deterministic_source_replayed_only_stage",
    "deterministic_source_current_only_fallback",
    "deterministic_source_replayed_only_fallback",
    "deterministic_storage_class_relocation",
    "deterministic_near_one_sided",
    "deterministic_wholesale_floor_current",
    "deterministic_wholesale_floor_replayed",
    "deterministic_side_flip_adjudicated",
    "model_merge_adjudicated",
    "model_decomposed",
    "model_context_merge",
    "model_side_take_reopen",
    "model_composition_reopen",
    "model_arity_repair",
    "deterministic_delete_adjudicated",
    "deterministic_replay_adjudicated",
    "deterministic_source_cur_rep",
    "deterministic_source_rep_cur",
    "deterministic_source_shared",
    "deterministic_source_union",
    "exact_history_reuse",
    "combination_search",
    "test_gated_side",
    "block_capture",
    "ordered_splice",
    "history_augmented_llm",
    "plain_llm",
    "starvation_preflight",
    "micro_patch_repair",
    "llm_whole_file_region",
    "manual",
    "patch_map_transport",
    "replay_planner",
)

#: Sentinel for candidates serialized before provenance existed. Consumers must
#: treat this as "unknown — infer the legacy way" rather than as a real value.
LEGACY_PROVENANCE = ""

#: Short human labels for reports. Keys are provenance values; the legacy empty
#: string maps to ``(legacy)`` so old candidates render something sane.
PROVENANCE_LABELS: dict[str, str] = {
    "deterministic_structural": "deterministic structural",
    "deterministic_empty_side": "empty-side fragment rule",
    "deterministic_docs_union": "docs-union (changelog append-only)",
    "deterministic_list_union": "list-union (name lists)",
    "deterministic_framed_union": "framed-union (halves completed by the shared closing lines)",
    "deterministic_deletion_respect_prune": "deletion-respect prune",
    "deterministic_brace_repair": "deterministic brace repair",
    "deterministic_pystring_repair": "deterministic python string-balance repair",
    "deterministic_string_close": "deterministic unterminated-string close",
    "deterministic_seam_delimiter": "deterministic seam-delimiter insertion",
    "deterministic_boundary_glue": "deterministic cross-unit docstring-glue repair",
    "deterministic_tree_absent_deletion": "tree-absent-member deletion (replayed splice)",
    "deterministic_generated_file_side": "deterministic generated-file side-take",
    "deterministic_gcc_fixit": "deterministic gcc fix-it",
    "deterministic_rename": "deterministic rename (gcc did-you-mean hint)",
    "deterministic_expected_token": "deterministic expected-token insertion",
    "deterministic_indented_block": "deterministic indented-block restore",
    "deterministic_paren_closer": "deterministic unmatched-paren closer",
    "deterministic_hunk_substitution": "deterministic hunk-level side substitution (error-site, base-aligned)",
    "deterministic_gate_pass_cache": "deterministic gate-pass cache restore (this session's gate verdict)",
    "deterministic_mismatch_closer": "deterministic mismatched-closer substitution (python)",
    "deterministic_triple_quote": "deterministic triple-quote closer (python)",
    "deterministic_cc_repair": "deterministic cc repair (gcc-diagnostic)",
    "deterministic_dup_eradication": "deterministic duplicate-definition eradication",
    "deterministic_coherence_repair": "deterministic coherence repair (a repaired buffer recorded as one whole-file pair)",
    "deterministic_import_dedup": "deterministic import dedup (a deduplicated buffer recorded as one whole-file pair)",
    "deterministic_signature_injection": "deterministic signature injection (an injected buffer recorded as one whole-file pair)",
    "deterministic_side_consistency_repair": "deterministic side-consistency repair",
    "deterministic_alternation_collapse": "deterministic alternation collapse (S27-extend)",
    "deterministic_side_consensus_repair": "deterministic side-consensus repair",
    "deterministic_preprocessor_repair": "deterministic preprocessor repair",
    "deterministic_unicode_ws_fold": "deterministic unicode whitespace fold",
    "deterministic_dead_code_repair": (
        "deterministic dead-statement deletion (S28-133; registered "
        "retroactively — the rung stamped it since S28-133 through a "
        "model_copy update dict whose syntax the source-scan missed)"),
    "deterministic_symbol_injection": "deterministic symbol injection (C1)",
    "deterministic_block_dedup": "identical-block dedup (S28-206: splice echo removal)",
    "deterministic_decl_signature_repair": (
        "decl/def signature coherence (TRIAL-R46 IC20: the stale"
        " declaration rewritten from its definition — php-0051's split"
        " refactor)"),
    "deterministic_signature_tail_weave": (
        "TRIAL-R57 IC-DECLDEF-MISMATCH weave — the other arm's"
        " parameter list wearing the used arm's qualifier (the"
        " cross-arm form both-dead signature tails need)"),
    "deterministic_decldef_alignment": (
        "TRIAL-R57 IC-DECLDEF-MISMATCH alignment — the definition"
        " rewritten to the header's declared parameter list +"
        " qualifiers"),
    "deterministic_parameter_coherence": (
        "parameter coherence (TRIAL-R48 IC22: the side whose signature"
        " declares the missing parameter restored for the signature"
        " unit — duckdb-0121's dropped uint32_t &alloc_size)"),
    "deterministic_include_local_dedup": (
        "include-vs-local adjudication (S30-157: the cross-file duplicate "
        "class — the added include dropped, local definitions kept)"),
    "deterministic_source_current_only": "source portfolio (current only)",
    "deterministic_source_replayed_only": "source portfolio (replayed only)",
    "deterministic_source_current_only_stage": "whole-file stage swap (current side)",
    "deterministic_source_replayed_only_stage": "whole-file stage swap (replayed side)",
    "deterministic_source_current_only_fallback": "whole-file fallback swap (current side)",
    "deterministic_source_replayed_only_fallback": "whole-file fallback swap (replayed side)",
    "deterministic_storage_class_relocation": "deterministic storage class relocation",
    "deterministic_near_one_sided": "deterministic near-one-sided takeover",
    "deterministic_wholesale_floor_current": "wholesale winner floor (current side)",
    "deterministic_wholesale_floor_replayed": "wholesale winner floor (replayed side)",
    "deterministic_side_flip_adjudicated": "S30-42 both-rewrite adjudication flip (the other pristine side, whole-file verified)",
    "model_merge_adjudicated": "TRIAL-R55 IC-ADVISORY-ROUTE confident-neither weave (one bounded model merge over a both-rewrite take, whole-file verified)",
    "model_decomposed": "M12-6 decomposed resolve (entity-component merges reassembled on the current frame)",
    "model_context_merge": "S30-175b context merge (one file-scope model merge for a context-owned failure, build-verified)",
    "model_side_take_reopen": (
        "suite-failure re-open of a side-taken unit (one bounded model weave "
        "over the units whose text was one side verbatim, the failing tests "
        "named; whole-file verified, then the gate)"),
    "model_composition_reopen": (
        "suite-failure re-pose of a composed unit (the resolve prompt and the "
        "failing tests, one bounded ask per unit a deterministic seat "
        "composed; whole-file verified, then the gate)"),
    # The repair that stamped this has left the tree. The stamp stays:
    # a recorded candidate that carries it must keep loading, and still
    # reads as model-made wherever a recorded pair is replayed.
    "model_arity_repair": (
        "compiler-named argument-count repair (one bounded model ask rewriting "
        "only the broken call statement; whole-file verified) — a repair that "
        "has since left the tree"),
    "deterministic_delete_adjudicated": "S30-47 delete-vs-rewrite adjudication (the deletion stands)",
    "deterministic_replay_adjudicated": "S30-47 delete-vs-rewrite adjudication (the replayed rewrite stands, verify-gated)",
    "deterministic_source_cur_rep": "source portfolio (current + replayed)",
    "deterministic_source_rep_cur": "source portfolio (replayed + current)",
    "deterministic_source_shared": "source portfolio (shared + distinct)",
    "deterministic_source_union": "source portfolio (git union merge)",
    "combination_search": "combination search",
    "test_gated_side": "test-gated side pick",
    "block_capture": "block-capture (keep/delete)",
    "ordered_splice": "ordered splice (block selection/order)",
    "exact_history_reuse": "exact history reuse",
    "history_augmented_llm": "history-augmented LLM",
    "plain_llm": "LLM",
    # TRIAL-R85 (nlohmann-0052 #s0): the starvation pre-flight's
    # synthetic skip-carrier (no model call — the draw was skipped
    # because the fixed prompt content exceeded half the window).
    "starvation_preflight": "starvation pre-flight (draw skipped)",
    "micro_patch_repair": "LLM micro-patch (build-error window)",
    "llm_whole_file_region": (
        "LLM whole-file region round (S31F-2: repair-against-base, "
        "region answer spliced back into the full file)"),
    "manual": "manual (human)",
    "patch_map_transport": "patch-map transport (mechanical)",
    "replay_planner": "replay planner (mechanical)",
    LEGACY_PROVENANCE: "(legacy)",
}

#: Provenance values produced by LLM-adjacent paths. Used by the
#: orchestrator to decide whether a candidate *might* be re-stamped
#: to ``history_augmented_llm`` once history confidence is known.
#: RR16-39: the model-side mechanisms were missing — a model_decomposed
#: or micro_patch_repair resolution classified as deterministic in the
#: drift-coverage seat (orchestrator) and, since RR40-09, the
#: composition guard's model-merge exemption (composition_guard).
LLM_PROVENANCES: frozenset[str] = frozenset({
    "plain_llm", "history_augmented_llm", "model_merge_adjudicated",
    "model_decomposed",
    "model_context_merge", "model_side_take_reopen",
    "model_composition_reopen",
    "model_arity_repair", "micro_patch_repair",
    "llm_whole_file_region",
})

#: RR42-01 (RF-869): the mechanisms whose output is a verbatim or
#: provably-safe replay of a validated state — the drift detector's
#: "deterministic" class, whose regressions are pre-existing by
#: construction. Every ``deterministic_*`` value plus the five named
#: replays. The remaining registered values (``manual``,
#: ``patch_map_transport``, ``replay_planner``) are neither model nor
#: validated replay, and with any unregistered stamp they classify
#: ``unknown`` — the fall-through is the LEAST-trusted class.
DETERMINISTIC_PROVENANCES: frozenset[str] = frozenset(
    p for p in PROVENANCE_VALUES if p.startswith("deterministic_")
) | frozenset({
    "exact_history_reuse", "combination_search", "test_gated_side",
    "block_capture", "ordered_splice",
    # TRIAL-R85: the starvation pre-flight's skip-carrier — pure
    # arithmetic (fixed content vs window), no model involvement; its
    # empty text is never accepted as content, so the deterministic
    # class is cosmetic bookkeeping, honestly machinery.
    "starvation_preflight",
})


def provenance_mechanism(provenance: str) -> str:
    """``"llm"``, ``"deterministic"``, or ``"unknown"`` for one stamp
    (decorated stamps classify through their base, RR29-82)."""
    p = LEGACY_PROVENANCE if provenance is None else str(provenance)
    for key in (p, base_provenance(p)):
        if key in LLM_PROVENANCES:
            return "llm"
        if key in DETERMINISTIC_PROVENANCES:
            return "deterministic"
    return "unknown"


def step_mechanism(provenances) -> str:
    """RR42-01 (RF-869): the coarse resolution class of a step's
    accepted provenances, for the behavioral-drift gate.

    ``"none"`` when there is nothing accepted (RR33-31: an escalated
    step); ``"deterministic"`` only when EVERY outcome is a validated
    replay; ``"llm"`` when every outcome is model-produced; ``"mixed"``
    for model and replay together; ``"unknown"`` as soon as any outcome
    is outside the vocabulary. ``unknown`` fires the advisory like
    ``llm`` and never feeds the drift monitor's ``pre_existing`` set —
    the old fall-through stamped ``manual``/mechanical-transport/legacy
    steps ``deterministic``, laundering their regressions out of every
    later model step's count."""
    kinds = {provenance_mechanism(p) for p in provenances}
    if not kinds:
        return "none"
    if kinds == {"deterministic"}:
        return "deterministic"
    if kinds == {"llm"}:
        return "llm"
    if kinds == {"llm", "deterministic"}:
        return "mixed"
    return "unknown"


def provenance_label(provenance: str) -> str:
    """Human label for a provenance value, falling back gracefully.

    RR29-82: a DECORATED stamp ("plain_llm+intent_coverage") labels
    by its base first — the decorated suffix is pipeline provenance,
    not a new mechanism the label table must enumerate."""
    key = provenance or LEGACY_PROVENANCE
    if key in PROVENANCE_LABELS:
        return PROVENANCE_LABELS[key]
    return PROVENANCE_LABELS.get(base_provenance(key), key)


def base_provenance(provenance: str) -> str:
    """RR29-82: the BASE of a possibly-decorated provenance stamp.

    The accept paths compose open values by concatenation
    ("plain_llm+intent_coverage", "+prefix_dedup",
    "+boundary_echo_strip", accumulated provenance_suffix) — the
    module's charter says "the complete set of provenance values"
    while the producer stamps beyond it, and every consumer had to
    reinvent the split (langs.py resolves "+"-stages by trying the
    full string, then each '+-separated base). This is that law,
    shared: the full string when it is itself a known base, else the
    leading '+'-separated segment."""
    p = LEGACY_PROVENANCE if provenance is None else str(provenance)
    if p in PROVENANCE_LABELS:
        return p
    return p.split("+", 1)[0] if p else p
