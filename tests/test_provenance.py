"""Tests for the explicit ResolutionProvenance enum (#9 step 8).

Three concerns:
- ``capybase.provenance``: the label/validity helpers + the value set is stable
  and complete (metrics/dry-run rely on it being a closed enum).
- Every candidate construction site stamps the right value (no site is missed).
- The value survives serialization to ``Experience`` (so the corpus can be sliced
  by mechanism for #9 metrics) and round-trips through old JSONL lines that
  predate the field (backward compatibility).

The accept-report ``_via_label`` re-routing is covered in test_accept_report.py;
here we focus on the enum, construction, and persistence.
"""

from __future__ import annotations

import json

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.memory.store import Experience, ExperienceStore
from capybase.provenance import (
    LEGACY_PROVENANCE,
    PROVENANCE_LABELS,
    PROVENANCE_VALUES,
    base_provenance,
    provenance_label,
)


# ---------------------------------------------------------------------------
# enum surface (the closed set + labels)
# ---------------------------------------------------------------------------


def test_provenance_values_match_spec():
    """The spec values are present, in a stable order."""
    assert PROVENANCE_VALUES == (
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
        "deterministic_alternation_collapse",  # RR57-62's own class
        "deterministic_side_consensus_repair",
        "deterministic_preprocessor_repair",
        "deterministic_unicode_ws_fold",  # TRIAL-R81's nbsp fold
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
        # RR26-06: the six production/langs-classified tags the
        # registry had drifted out of (orchestrator fallbacks,
        # storage-class relocation, the exact/near-one-sided
        # classes langs.py safety-calibrates)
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
        # TRIAL-R85: the starvation pre-flight's skip-carrier.
        "starvation_preflight",
        "micro_patch_repair",
        "llm_whole_file_region",
        "manual",
        # RR20-23: the two mechanical ids the dry-run emits —
        # registered so is_valid passes and the metrics table carries
        # transport rescues.
        "patch_map_transport",
        "replay_planner",
    )


def test_every_value_has_a_human_label():
    """No value can be added without a label — metrics/reports depend on it."""
    for v in PROVENANCE_VALUES:
        assert v in PROVENANCE_LABELS, f"missing label for {v!r}"
        assert PROVENANCE_LABELS[v], f"empty label for {v!r}"


def test_provenance_label_falls_back_to_input_for_unknown():
    """An unknown value renders itself rather than crashing."""
    assert provenance_label("plain_llm") == "LLM"
    assert provenance_label("history_augmented_llm") == "history-augmented LLM"
    assert provenance_label(LEGACY_PROVENANCE) == "(legacy)"
    # Unknown future value: render the raw string, don't crash.
    assert provenance_label("future_mechanism") == "future_mechanism"


# ---------------------------------------------------------------------------
# candidate construction sites stamp the right value
# ---------------------------------------------------------------------------


def _unit() -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=0, path="cfg.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="a = 1"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="a = 1\nb = 2"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="a = 1\nc = 3"),
        original_worktree_text="a = 1", marker_span=(0, 0),
    )


def test_candidate_default_provenance_is_legacy_empty():
    """A candidate built without provenance (e.g. _failed_candidate, old code)
    defaults to the legacy empty string, not None or a guess."""
    cand = CandidateResolution(
        candidate_id="u:c", unit_id="u", model_name="m",
        prompt_version="p", resolved_text="x",
    )
    assert cand.provenance == LEGACY_PROVENANCE


def test_structural_candidate_carries_structural_provenance():
    """The structural resolver stamps deterministic_structural."""
    from capybase.orchestrator import Orchestrator
    import inspect

    # We assert the stamp exists in the source rather than spinning up a full
    # resolver pass: the stamp is a literal at the construction site.
    src = inspect.getsource(Orchestrator._try_structural_resolve)
    assert 'provenance="deterministic_structural"' in src


def _enclosing_def(text: str, offset: int) -> str:
    """The name of the nearest ``def`` above ``offset`` in ``text``."""
    import re
    names = re.findall(r"(?m)^[ \t]*def (\w+)\(", text[:offset])
    return names[-1] if names else ""


def _extract_call_sites(text: str, name: str) -> "list[tuple[int, str]]":
    """Yield ``(offset, body)`` of each balanced ``name(...)`` call in ``text``.

    Walks matching parens (respecting strings and skipping comments) so a
    ``)`` inside an f-string or a nested call doesn't prematurely close the
    match — a naive non-greedy regex trips on e.g. ``f"...balance={bal:.2f})"``.
    A comment's apostrophe is skipped the same way: the comment-blind walk
    took it for the opening of a string, stayed in one past the call's end,
    and ran a construction's body on into the next function — which hid
    that function's own construction from the scan.
    """
    sites: "list[tuple[int, str]]" = []
    i = 0
    needle = name + "("
    while True:
        start = text.find(needle, i)
        if start == -1:
            break
        depth = 1
        j = start + len(needle)
        in_str: str | None = None
        while j < len(text) and depth > 0:
            c = text[j]
            if in_str:
                if c == "\\":
                    j += 2
                    continue
                if c == in_str:
                    in_str = None
            elif c in ('"', "'"):
                in_str = c
            elif c == "#":
                nl = text.find("\n", j)
                if nl == -1:
                    break
                j = nl
                continue
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            j += 1
        sites.append((start, text[start:j]))
        i = j
    return sites


def test_the_site_walker_ends_a_call_at_its_own_paren():
    """A comment's apostrophe inside one call's arguments left the walker in
    a "string" past the call's end: the body ran on into the next function,
    and the construction there was never scanned as a site of its own — how
    the guard below missed that _failed_candidate's exemption had gone
    stale."""
    src = (
        "def propose():\n"
        "    cand = CandidateResolution(  # the model's answer\n"
        "        resolved_text=resolved_text,\n"
        '        provenance="plain_llm",\n'
        "    )\n"
        "    return cand\n"
        "\n"
        "def _failed_candidate():\n"
        "    return CandidateResolution(\n"
        '        resolved_text="",\n'
        "        failure_kind=failure_kind,\n"
        "    )\n")
    sites = _extract_call_sites(src, "CandidateResolution")
    assert [_enclosing_def(src, start) for start, _body in sites] == [
        "propose", "_failed_candidate"]
    assert "failure_kind" not in sites[0][1]


def test_each_resolution_site_stamps_a_known_provenance():
    """Guard: every CandidateResolution(...) in the orchestrator and
    resolution_engine sets a provenance that is a valid enum value. Catches a
    future construction site that forgets the field."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1] / "src" / "capybase"
    # RF-811 moved-law carry: the split moved CandidateResolution
    # construction sites into the concern modules; the site scan
    # covers them.
    files = [root / f"{_m}.py" for _m in ("orchestrator", "test_execution", "reporting", "interactive",
                "whole_file_sides", "adjudication_prompts",
                "deterministic_rungs", "takeover", "era_votes",
                "whole_file_outcomes", "cross_unit",
                "model_profiles", "critic_dedup", "micro_ops",
                "dup_definition_evidence", "diagnostic_text",
                "edit_patterns", "marker_sides", "unit_outcomes")] + [
        root / "resolution_engine.py"]
    for f in files:
        text = f.read_text()
        for start, body in _extract_call_sites(text, "CandidateResolution"):
            # _failed_candidate builds technical-failure candidates that are
            # never accepted/recorded — they may omit provenance (legacy "").
            # The site is named by its function: an expression of its body
            # (it once read needs_human=True) goes stale when the body
            # changes, and the stale exemption then hides nothing.
            is_failed = _enclosing_def(text, start) == "_failed_candidate"
            # f-string provenance (e.g. f"deterministic_source_{side}_only"):
            # validate the STATIC head — the interpolation must produce a
            # valid value (checked at runtime by the registration test).
            pm = re.search(r'provenance\s*=\s*"([^"]*)"', body)
            pfm = re.search(r'provenance\s*=\s*f"([^"\{]*)', body)
            if pm:
                tag = pm.group(1)
                assert tag == LEGACY_PROVENANCE or base_provenance(tag) in PROVENANCE_LABELS, (
                    f"{f.name}: invalid provenance {tag!r}")
            elif pfm:
                head = pfm.group(1)
                assert any(v.startswith(head) for v in PROVENANCE_VALUES), (
                    f"{f.name}: f-string provenance head {head!r} matches no "
                    f"registered value")
            
            elif (pt := re.search(
                    r'provenance\s*=\s*\(\s*"([^"]*)"\s+if\b.*?\belse\s+'
                    r'"([^"]*)"\s*\)', body, re.S)) and all(
                    t == LEGACY_PROVENANCE
                    or base_provenance(t) in PROVENANCE_LABELS
                    for t in pt.groups()):
                # A two-literal ternary (e.g. the unit-variant stamp's
                # family pick): both arms are static values, validated
                # here like the plain literal above.
                pass
            elif re.search(r'provenance\s*=\s*\w+\.(?:get|__getitem__)', body):
                # Dynamic lookup (e.g. _PROV_MAP.get(cand_id)) — the values
                # are validated at runtime via PROVENANCE_VALUES registration.
                # The static scanner can't follow dict lookups, so we skip
                # these. The PROVENANCE_VALUES tuple + the registration test
                # (test_provenance_values_match_spec) covers correctness.
                continue
            else:
                assert is_failed, (
                    f"{f.name}: CandidateResolution site missing provenance and is "
                    f"not the _failed_candidate path:\n{body[:160]}"
                )


# ---------------------------------------------------------------------------
# Experience persistence + backward compatibility
# ---------------------------------------------------------------------------


def test_experience_round_trips_provenance(tmp_path):
    """Provenance survives to_dict/from_dict so the corpus can be sliced."""
    store = ExperienceStore(tmp_path / "exp.jsonl")
    store.append(
        Experience(
            example=__import__(
                "capybase.conflict_model", fromlist=["HistoricalExample"]
            ).HistoricalExample(
                summary="cfg.py:u", base="a", current="b", replayed="c",
                resolved="bc", source="s",
            ),
            outcome="accepted",
            language="python",
            path="cfg.py",
            provenance="exact_history_reuse",
        )
    )
    loaded = list(store)
    assert len(loaded) == 1
    assert loaded[0].provenance == "exact_history_reuse"
    assert loaded[0] in store.accepted()


def test_old_jsonl_line_without_provenance_loads_as_legacy(tmp_path):
    """A pre-step-8 JSONL line (no provenance key) loads as the legacy empty
    string — no KeyError, no crash. Backward compatibility for existing repos."""
    p = tmp_path / "exp.jsonl"
    # An old-style line: every field except provenance.
    old = {
        "example": {
            "summary": "cfg.py:u", "base": "a", "current": "b",
            "replayed": "c", "resolved": "bc", "source": "s",
        },
        "outcome": "accepted",
        "language": "python",
        "path": "cfg.py",
        "session_id": "s",
        "unit_id": "u",
        "validator_features": {},
        "risk_score": None,
        "retry_count": 0,
        "history_features": {},
    }
    p.write_text(json.dumps(old) + "\n")
    store = ExperienceStore(p)
    loaded = list(store)
    assert len(loaded) == 1
    assert loaded[0].provenance == LEGACY_PROVENANCE


def test_to_dict_includes_provenance_key():
    """to_dict always emits the key (so a fresh store is uniformly shaped)."""
    e = Experience(
        example=__import__(
            "capybase.conflict_model", fromlist=["HistoricalExample"]
        ).HistoricalExample(
            summary="x", base="a", current="b", replayed="c", resolved="d", source="s",
        ),
        outcome="accepted",
    )
    d = e.to_dict()
    assert "provenance" in d
    assert d["provenance"] == LEGACY_PROVENANCE


def test_rr16_39_the_three_provenance_surfaces_cannot_drift():
    """RR16-39: ResolutionProvenance claimed to be the single source
    of truth while listing 12 of 56 mechanisms — 43 valid values
    (deterministic_brace_repair, model_decomposed, micro_patch_repair,
    ...) were type violations for any annotated consumer, and
    LLM_PROVENANCES carried plain_llm alone, classifying every other
    model-side resolution as deterministic in the drift seat. A
    FOURTH surface the report missed: deterministic_dead_code_repair
    was emitted by the orchestrator but listed NOWHERE except the
    label map. The Literal is rebuilt from PROVENANCE_VALUES' order
    and this freeze makes drift impossible to reintroduce silently."""
    from typing import get_args
    from capybase.provenance import (
        LLM_PROVENANCES, PROVENANCE_LABELS, PROVENANCE_VALUES,
        ResolutionProvenance,
    )
    lit = set(get_args(ResolutionProvenance))
    values = set(PROVENANCE_VALUES)
    labels = set(PROVENANCE_LABELS) - {""}   # "" = LEGACY, by design
    assert lit == values, "the Literal drifted from PROVENANCE_VALUES"
    assert labels == values, "the label map drifted from PROVENANCE_VALUES"
    assert len(values) >= 56
    # the fourth surface: the emitted-but-unlisted mechanism
    assert "deterministic_dead_code_repair" in values
    # the LLM-adjacent union covers every model-side mechanism
    assert LLM_PROVENANCES >= {
        "plain_llm", "history_augmented_llm",
        "model_merge_adjudicated", "model_decomposed",
        "model_context_merge", "model_side_take_reopen",
        "model_composition_reopen",
        "model_arity_repair", "micro_patch_repair",
        "llm_whole_file_region"}


def test_rr20_23_transport_and_planner_ids_registered():
    """RR20-23 (fails pre-fix: is_valid False, raw-string label, absent
    from PROVENANCE_VALUES — the dry-run's mechanism breakdown table
    skipped every transport rescue): the dry-run emits
    patch_map_transport / replay_planner as mechanism provenance; the
    registry now carries all three artifacts for both."""
    from capybase.provenance import (
        PROVENANCE_LABELS, PROVENANCE_VALUES, provenance_label)
    for p in ("patch_map_transport", "replay_planner"):
        assert p in PROVENANCE_VALUES
        assert p in PROVENANCE_LABELS
        assert provenance_label(p) != p   # a human label, not the raw id


def test_rr26_06_production_tags_and_none_symmetry():
    """RR26-06: the production/classified tags register on all
    surfaces, and None reads as the legacy empty string."""
    from capybase.provenance import (
        PROVENANCE_LABELS, PROVENANCE_VALUES, provenance_label)

    # RR57-39: deterministic_exact/deterministic_exact_reuse left
    # with the dead values (no producer in src/; the fixtures migrated
    # to exact_history_reuse)
    for tag in (
            "deterministic_source_current_only_fallback",
            "deterministic_source_replayed_only_fallback",
            "deterministic_storage_class_relocation",
            "deterministic_near_one_sided",
            "exact_history_reuse"):
        assert tag in PROVENANCE_VALUES
        assert tag in PROVENANCE_LABELS
        assert provenance_label(tag)
    # None and the legacy empty string agree
    assert provenance_label(None) == "(legacy)"
    assert provenance_label("") == "(legacy)"
