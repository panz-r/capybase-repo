"""RF-811: the orchestrator split's own contract pins.

The decomposition (stages 1-5) moved ~7,300 lines verbatim into 17
concern modules. These pins hold the split's structural laws:
re-export identity (the compatibility surface), the monkeypatch-seam
law (a patch on capybase.orchestrator.<name> intercepts orchestrator
call sites), and the headroom tripwire.
"""

from __future__ import annotations

import ast
import inspect
import re
from pathlib import Path

import pytest

import capybase.orchestrator as O

REPO = Path(__file__).resolve().parent.parent

#: every extraction stage's module and its re-imported names — the
#: compatibility surface the ~200-file test suite rides on.
SPLIT_MODULES = {
    "unit_outcomes": ["UnitOutcome", "StepResult"],
    "diagnostic_text": [
        "_error_class", "_hard_failure_signature", "_FIXIT_RE",
        "_count_gcc_errors", "_exptok_variants", "_try_boundary_glue",
        "_categorize_failure_mode", "_python_mismatch_closer_fix",
        "_python_triple_quote_fix"],
    "edit_patterns": [
        "_is_statement_line", "_extract_edit_pattern",
        "_instantiate_pattern", "_strip_boundary_echo",
        "_try_boundary_echo_strip"],
    "marker_sides": ["_resolved_buffer"],
    "deterministic_rungs": [
        "_try_deterministic_brace_repair", "_try_gcc_fixit_repair",
        "_try_deterministic_pystring_repair", "_try_include_local_dedup",
        "_try_deterministic_dead_code_repair",
        "_try_deterministic_cc_repair",
        "_try_duplicate_eradication_repair",
        "_try_side_consistency_repair", "_try_side_consensus_repair",
        "_try_deterministic_prefix_dedup"],
    "dup_definition_evidence": [
        "_enrich_duplicate_definition_failures", "_DUP_DEF_MARKERS",
        "_shared_context_duplicate_definitions"],
    "era_votes": ["_era_vote", "_era_vote_conflicts", "_file_era_note"],
    "whole_file_sides": [
        "_try_whole_file_portfolio", "_true_stage_sides",
        "_whole_file_side_candidates", "_marker_side_text"],
    "micro_ops": ["_try_signature_injection", "_micro_extract_brace_block"],
    "adjudication_prompts": [
        "ADJUDICATION_CONFIDENCE_FLOOR", "_safe_conf",
        "_whole_side_adjudication_prompt",
        "_subsumption_adjudication_prompt"],
    "takeover": ["_takeover_land", "_BUNDLE_UNSET",
                 "_LOCKFILE_TAKEOVER_NAMES"],
    "critic_dedup": ["_dedupe_critic_warnings"],
    "whole_file_outcomes": [
        "reconcile_whole_file_outcomes", "RepairOscillationTracker"],
    "cross_unit": ["_splice_context_snippet", "_cross_unit_arity_mismatches"],
    "model_profiles": ["_run_shadows", "_apply_model_profile"],
    "test_execution": ["_classify_build_error_lines", "_repo_has_cargo"],
    "reporting": [],
    "interactive": ["_default_stdin_reader", "_toml_dump_config"],
    "continue_stash": ["stash_dirty_for_continue",
                       "return_after_continue"],
    # a mixin, not a re-import surface: its members are methods the
    # orchestrator inherits (the stage-5 law); listed so the acyclicity
    # and size pins cover it
    "empty_side": [],
    "deletion_respect": [],
    "stall_frame_fork": [],
    "series_recovery": [],
}


def test_empty_side_family_is_a_mixin_the_orchestrator_inherits():
    """The empty-side rule and its decision fork moved verbatim out of
    orchestrator.py as self-bound methods: they stay on Orchestrator
    through inheritance (instance overrides and getsource keep working),
    the stage read still resolves through orchestrator's globals (the
    one patch seam the family crosses), and no bare call of the seam
    name remains on the module side."""
    import inspect
    import re
    from capybase.empty_side import EmptySideMixin
    assert O.Orchestrator.__mro__[5] is EmptySideMixin  # after the stage-5 mixins
    for name in ("_empty_side_stage_sides", "_try_empty_side_fragment",
                 "_empty_side_decision_fork", "_dr_union",
                 "_accept_empty_side_winner", "_subject_note"):
        assert name in EmptySideMixin.__dict__
        assert getattr(O.Orchestrator, name) is getattr(EmptySideMixin, name)
        assert "def " + name.split(".")[0] in inspect.getsource(
            getattr(O.Orchestrator, name))
    assert O.Orchestrator._FORK_HONOR is EmptySideMixin._FORK_HONOR
    text = (REPO / "src/capybase/empty_side.py").read_text()
    assert not re.search(r"(?<![.\w])_true_stage_sides\(", text)
    assert "_orch_mod._true_stage_sides(" in text


def test_the_deletion_respect_family_is_a_mixin_the_orchestrator_inherits():
    """The deletion-respect family — the pre-stage swap and its mirror the
    prune, the build adjudication both pass and the targeted build
    verdict it reads, and the acceptance entry the arms share — moved
    verbatim out of orchestrator.py as self-bound methods: they stay on
    Orchestrator through inheritance (instance overrides and getsource
    keep working), the two patch seams the family crosses (the stage
    read and the brace check) resolve through orchestrator's globals,
    and no bare call of either name remains on the module side. The
    probe-capture helper the arms share with the other probe seats
    stayed in the orchestrator."""
    import re
    from capybase.deletion_respect import DeletionRespectMixin
    assert O.Orchestrator.__mro__[6] is DeletionRespectMixin  # after the empty-side mixin
    for name in ("_swap_build_verdict", "_deletion_respect_build_adjudication",
                 "_try_deletion_respect_swap", "_deletion_respect_candidate",
                 "_try_deletion_respect_prune"):
        assert name in DeletionRespectMixin.__dict__
        assert getattr(O.Orchestrator, name) is getattr(DeletionRespectMixin, name)
    text = (REPO / "src/capybase/deletion_respect.py").read_text()
    for seam in ("_true_stage_sides", "_braces_balanced"):
        assert not re.search(r"(?<![.\w])" + seam + r"\(", text), seam
        assert "_orch_mod." + seam + "(" in text, seam
    orch = (REPO / "src/capybase/orchestrator.py").read_text()
    for name in ("_swap_build_verdict", "_try_deletion_respect_swap",
                 "_try_deletion_respect_prune"):
        assert "def " + name + "(" not in orch, name
    assert "def _pre_probe_capture(" in orch   # the shared helper stayed


def test_reexport_identity():
    """Every moved name resolves from capybase.orchestrator to the
    SAME object its concern module defines — the re-import blocks are
    the compatibility surface; a shadowing redefinition anywhere
    breaks the suite's imports and patch seams silently."""
    import importlib
    checked = 0
    for mod_name, names in SPLIT_MODULES.items():
        mod = importlib.import_module(f"capybase.{mod_name}")
        for n in names:
            home = getattr(mod, n)
            via_o = getattr(O, n)
            assert via_o is home, (
                f"{mod_name}.{n} drifted from the orchestrator "
                f"re-export (identity broken)")
            checked += 1
    assert checked >= 40, f"suspiciously small surface: {checked}"


def test_mixin_methods_are_real_orchestrator_methods():
    """The stage-5 mixins keep the methods on Orchestrator through
    inheritance — instance overrides and getsource keep working."""
    import inspect
    for name in ("_run_tests", "_summarize", "interactive_resolve"):
        fn = getattr(O.Orchestrator, name)
        assert name in dir(O.Orchestrator)
        assert "def " + name in inspect.getsource(fn)  # MRO-resolved
    assert [c.__name__ for c in O.Orchestrator.__mro__][:5] == [
        "Orchestrator", "JuryPipelineMixin", "TestExecutionMixin",
        "ReportingMixin", "InteractiveMixin"]


def test_monkeypatch_seam_still_intercepts_orchestrator_callsites(
        monkeypatch):
    """The seam law, honestly stated: a patch on
    capybase.orchestrator.<moved name> intercepts orchestrator-side
    call sites because (a) orchestrator's class code resolves free
    names through the orchestrator module globals (identity checked),
    (b) the call site really calls the moved name (a live Call node in
    the method's AST), and (c) no local Store shadows it. Behavioral
    interception coverage lives in test_repair_guard_s28 (an
    orchestrator-side consumer) and test_block_dedup_s28 (the rung
    side, carried)."""
    import ast
    import inspect
    import textwrap
    calls = []
    monkeypatch.setattr(O, "_resolved_buffer",
                        lambda original, accepted: (
                            calls.append(1), "x = 1\n")[1])
    fn = O.Orchestrator.manual
    assert fn.__globals__ is vars(O), (
        "manual() resolves free names through orchestrator globals — "
        "the patch rebinds exactly that dict")
    method_src = inspect.getsource(fn)
    body = ast.parse(textwrap.dedent(method_src))
    called = any(isinstance(n, ast.Call)
                 and isinstance(n.func, ast.Name)
                 and n.func.id == "_resolved_buffer"
                 for n in ast.walk(body))
    shadowed = any(isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)
                   and n.id == "_resolved_buffer"
                   for n in ast.walk(body))
    assert called and not shadowed, (
        "manual() calls _resolved_buffer as a free global — the "
        "interception is by construction")
    assert O._resolved_buffer("orig", None) == "x = 1\n" and calls


#: The seam's module-side call sites. Every private name the orchestrator
#: module imports from ``capybase.*`` at module scope is a patch surface,
#: and since the split a moved function's calls to moved siblings resolve
#: through the new home's globals. A bare call of such a name outside
#: orchestrator.py is therefore a site a patch on
#: ``capybase.orchestrator.<name>`` cannot intercept. This map records
#: where those sites are, for EVERY name that has one. The guard iterates
#: over the names the module imports, not over a hand-listed few, so a
#: site appearing on a name nobody listed fails it as surely as one on a
#: listed name.
#:
#: Dispositions. ``_resolved_buffer`` and ``_whole_file_side_candidates``
#: are patched on both bindings by the tests that drive a module-side
#: site (test_block_dedup_s28, test_full_file_context,
#: test_trial_r41_fixes). ``_takeover_resurrection_blocks``: the rescue's
#: check resolves through orchestrator, the landing's through takeover,
#: and test_r75_ic1_churn_evidence_flip patches both. The era seam
#: (``_true_stage_sides``) and reporting's ``_run_shadows`` route through
#: orchestrator's globals and have no bare site, so they are not in the
#: map. Every other name here: no test patches its orchestrator binding,
#: so none of its sites is a test's false pass today.
SEAM_MODULE_SIDE_SITES = {
    "_boundary_windowed_overlap_len": {"edit_patterns"},
    "_boundary_windowed_suffix_overlap_len": {"edit_patterns"},
    "_brace_delta": {"takeover"},
    "_braces_balanced": {
        "deterministic_rungs", "merge_intent", "verification",
        "whole_file_sides",
    },
    "_category_seq_to_tokens": {"edit_patterns"},
    "_clip_side_diff": {"adjudication_prompts"},
    "_count_gcc_errors": {"deterministic_rungs"},
    "_critic_cosine": {"critic_dedup"},
    "_critic_warning_text": {"critic_dedup"},
    "_delta_evidence_block": {"adjudication_prompts"},
    "_detect_cross_unit_coordination": {"cross_unit"},
    "_dup_def_side_recommendation": {"dup_definition_evidence"},
    "_dup_eradication_regions": {"deterministic_rungs"},
    "_emit_wf_side_decline": {"whole_file_sides"},
    "_era_vote_conflicts": {"whole_file_sides"},
    "_era_vote_decisive": {"whole_file_sides"},
    "_error_class": {"diagnostic_text"},
    "_find_def_context": {"dup_definition_evidence"},
    # its one bare caller is the character-bounds helper beside it (the
    # fix-it applier calls that one; no test patches this name)
    "_fixit_slice_bounds": {"diagnostic_text"},
    "_fragment_share": {"whole_file_outcomes", "whole_file_sides"},
    "_has_python_project": {"test_execution"},
    "_is_statement_line": {"deterministic_rungs"},
    "_json_decision_footer": {"adjudication_prompts"},
    "_loser_absent_lines": {"adjudication_prompts"},
    "_lost_both_sides_lines": {"whole_file_sides"},
    "_marker_side_text": {"jury_pipeline", "whole_file_sides"},
    "_micro_extract_brace_block": {"micro_ops"},
    "_overlap_is_actionable": {"edit_patterns"},
    "_parse_failure_line": {"cross_unit", "diagnostic_text"},
    "_phase2_fallback_build_cmd": {"test_execution"},
    "_py_dup_eradication_regions": {"deterministic_rungs"},
    "_py_name_def_count": {"deterministic_rungs"},
    "_python_seam_delimiter_variants": {"deterministic_rungs"},
    "_reconstruct_sides_from_markers": {"whole_file_sides"},
    "_repo_has_cargo": {"test_execution"},
    "_resolved_buffer": {
        "cross_unit", "deterministic_rungs", "interactive",
        "jury_pipeline", "whole_file_sides",
    },
    "_rest_definition_evidence": {"dup_definition_evidence"},
    "_retain_series_choice_point": {"whole_file_sides"},
    "_safe_conf": {"consensus"},
    "_same_statement_head": {"deterministic_rungs"},
    "_scan_fn_definitions": {"cross_unit"},
    "_scan_free_calls": {"cross_unit"},
    "_side_failure_block": {"adjudication_prompts"},
    "_strip_boundary_echo": {"edit_patterns"},
    "_takeover_resurrection_blocks": {"takeover"},
    "_tokenize_for_pattern": {"edit_patterns"},
    "_unescape_fixit_text": {"deterministic_rungs"},
    "_unit_side_texts": {"conflict_extractor", "sbcr"},
    "_whole_file_side_candidates": {"whole_file_sides"},
    "_whole_side_churn": {"adjudication_prompts", "whole_file_sides"},
}

#: Names from the map that test files patch on the orchestrator alone.
#: Each of these drives an orchestrator-side consumer, where the patch
#: holds. A new name here is a test patching a name whose module-side
#: sites it may be driving: look at the path it drives, dual-patch it or
#: route the site, then record what was found.
SEAM_PATCHED_ON_ORCHESTRATOR_ALONE = {
    "_resolved_buffer": {
        "test_declaration_mode_s28.py", "test_orchestrator_split.py",
        "test_repair_guard_s28.py", "test_terminal_arms_s28.py",
        # the terminal beam's own decline pin: it raises the splice at
        # the rescue's two orchestrator-side seats, where the patch holds
        "test_terminal_beam_s29.py"},
}

_SRC = REPO / "src" / "capybase"


def _seam_reexports() -> set[str]:
    """Private names the orchestrator module imports from capybase.* at
    module scope."""
    tree = ast.parse((_SRC / "orchestrator.py").read_text())
    names: set[str] = set()
    for node in tree.body:
        if (isinstance(node, ast.ImportFrom) and node.module
                and node.module.startswith("capybase")):
            names |= {(a.asname or a.name) for a in node.names}
    return {n for n in names if n.startswith("_")}


def _bare_call_modules(name: str) -> set[str]:
    """Modules beside the orchestrator that call ``name`` bare. An
    attribute-routed call (``_orch_mod.<name>``) resolves through
    orchestrator's globals by construction: the sanctioned form, not a
    bypass."""
    found = set()
    for f in _SRC.glob("*.py"):
        if f.name == "orchestrator.py":
            continue
        text = f.read_text()
        calls = len(re.findall(r"(?<![.\w])" + re.escape(name) + r"\(", text))
        defs = len(re.findall(r"def " + re.escape(name) + r"\(", text))
        if calls - defs > 0:
            found.add(f.stem)
    return found


_SETATTR = re.compile(
    r"\.setattr\(\s*(\"[^\"]+\"|'[^']+'|[\w\.]+)\s*,\s*(\"[^\"]+\"|'[^']+')")


def _module_aliases(text: str) -> dict[str, set[str]]:
    """The local names a test file binds to a capybase module. A file that
    binds a module some other way and patches through that name is
    simply not seen."""
    out: dict[str, set[str]] = {
        "orchestrator": {"orchestrator", "orch_mod", "O"}}
    for m in re.finditer(r"import capybase\.(\w+) as (\w+)", text):
        out.setdefault(m.group(1), set()).add(m.group(2))
    for m in re.finditer(r"from capybase import (\w+) as (\w+)", text):
        out.setdefault(m.group(1), set()).add(m.group(2))
    for m in re.finditer(r"from capybase import (\w+)\b(?! as)", text):
        out.setdefault(m.group(1), set()).add(m.group(1))
    for block in re.findall(r"from capybase import \(([^)]*)\)", text):
        for name in re.findall(r"^(\w+)\s*,?\s*$", block, re.M):
            out.setdefault(name, set()).add(name)
    for m in re.finditer(
            r"(\w+)\s*=\s*importlib\.import_module\(\s*[\"']capybase\.(\w+)[\"']",
            text):
        out.setdefault(m.group(2), set()).add(m.group(1))
    return out


def _patched_on_orchestrator_alone(sites: dict) -> dict[str, set[str]]:
    """Test files that patch a mapped name on the orchestrator without
    patching one of its module-side bindings in the same file."""
    alone: dict[str, set[str]] = {}
    for f in sorted((REPO / "tests").glob("*.py")):
        text = f.read_text()
        aliases = _module_aliases(text)
        on_orch: set[str] = set()
        on_side: set[str] = set()
        for m in _SETATTR.finditer(text):
            target, name = m.group(1), m.group(2)[1:-1]
            if name not in sites:
                continue
            if target[0] in "\"'":
                path = target[1:-1].split(".")
                if path[:2] == ["capybase", "orchestrator"]:
                    on_orch.add(name)
                elif len(path) > 1 and path[1] in sites[name]:
                    on_side.add(name)
            else:
                holder = target.split(".")[-1]
                module = next((mod for mod, bound in aliases.items()
                               if holder in bound or target in bound), None)
                if module == "orchestrator":
                    on_orch.add(name)
                elif module in sites[name]:
                    on_side.add(name)
        for name in on_orch - on_side:
            alone.setdefault(name, set()).add(f.name)
    return alone


def _describe(got: dict, want: dict) -> str:
    new = {k: sorted(v) for k, v in got.items() if k not in want}
    gone = sorted(k for k in want if k not in got)
    changed = {k: (sorted(want[k]), sorted(got[k]))
               for k in want.keys() & got.keys() if want[k] != got[k]}
    return (f"new: {new}; gone: {gone}; "
            f"changed, recorded then now: {changed}")


def test_seam_module_side_callsites_are_the_recorded_map():
    """The split review's F3 guard, open over the seam: the module-side
    call sites of every re-exported private name are the recorded ones.
    A site appearing on any of them fails this pin and forces the
    co-moved-caller audit: dual-patch the driving test or route the site
    through orchestrator's globals (the era_votes/reporting seam-note
    form), then update the map."""
    sites = {name: mods for name in sorted(_seam_reexports())
             if (mods := _bare_call_modules(name))}
    assert sites == SEAM_MODULE_SIDE_SITES, _describe(
        sites, SEAM_MODULE_SIDE_SITES)


def test_a_seam_name_is_not_patched_on_the_orchestrator_alone_unrecorded():
    """The hazard the map exists for: a test patches a name on the
    orchestrator and drives a path that reaches one of its module-side
    sites, where the patch does not hold, so the test passes or fails for
    a reason other than the one it states. The tests that patch a mapped
    name on the orchestrator alone are recorded. A new one is not a fault
    in the product; it is the question the record makes be asked."""
    alone = _patched_on_orchestrator_alone(SEAM_MODULE_SIDE_SITES)
    assert alone == SEAM_PATCHED_ON_ORCHESTRATOR_ALONE, _describe(
        alone, SEAM_PATCHED_ON_ORCHESTRATOR_ALONE)


def test_every_split_module_far_under_the_cap():
    """The hard cap census (test_no_external_sources) enforces
    < 2,000,000 per tracked file; the tripwire here catches drift far
    earlier so the cap never bites mid-round again."""
    o = (REPO / "src/capybase/orchestrator.py").stat().st_size
    assert o < 1_750_000, (
        f"orchestrator.py at {o:,} bytes — the RF-811 headroom is "
        f"gone; re-triage before the cap census forces it")
    for mod in SPLIT_MODULES:
        m = (REPO / f"src/capybase/{mod}.py").stat().st_size
        assert m < 200_000, (mod, m)


def test_three_seats_live_outside_the_orchestrator():
    """The tripwire above is a cap, and three self-contained seats had
    crowded it to a few hundred bytes. The two line seats — the file gate
    on a repaired buffer, and the both-sides line check — live in
    whole_file_sides beside the function they call; the landing gate of the
    two whole-commit landings lives in patch_map, which owns the landings
    it judges. Each keeps a delegating method under its old name, so every
    caller and every test seam is unchanged."""
    import capybase.patch_map.landing_gate as landing
    import capybase.whole_file_sides as sides
    for module, name, method in (
            (sides, "line_repair_gate", "_line_repair_gate"),
            (sides, "both_sides_line_check", "_both_sides_line_check"),
            (landing, "transport_landing_gate", "_transport_landing_gate")):
        assert callable(getattr(module, name)), (module.__name__, name)
        src = inspect.getsource(getattr(O.Orchestrator, method))
        assert f"{name}(self," in src and src.count("\n") <= 8, src


def test_the_stall_frame_family_lives_outside_the_orchestrator():
    """The tripwire above is a cap, and the stall frame fork's family had
    crowded it over. Four seats of one subject — the fork, its multi-file
    frame probe, the attribution and the side texts they read — live in
    stall_frame_fork, moved together so the family's calls stay inside
    one module. Each keeps a delegating method under its old name, so
    every caller and every test seam is unchanged."""
    import capybase.stall_frame_fork as fork
    for name, method in (
            ("stall_stage_sides", "_stall_stage_sides"),
            ("stall_attributed_path", "_stall_attributed_path"),
            ("stall_multi_frame_probe", "_stall_multi_frame_probe"),
            ("try_stall_frame_fork", "_try_stall_frame_fork")):
        assert callable(getattr(fork, name)), name
        src = inspect.getsource(getattr(O.Orchestrator, method))
        assert f"{name}(self," in src and src.count("\n") <= 8, src
    # the era seam is routed, not bypassed: the one private name the
    # family reads resolves through the orchestrator's globals
    home = (REPO / "src/capybase/stall_frame_fork.py").read_text()
    assert "_orch_mod._true_stage_sides(" in home
    assert not re.search(r"(?<![.\w])_true_stage_sides\(", home)


def test_the_series_recovery_family_lives_outside_the_orchestrator():
    """The tripwire above is a cap, and one family out was not headroom
    enough. The series recovery seat's family — the seat itself, its
    disposition and its named decline, the counterfactual probe and its
    adoption, the lineage consult and the store's path, and the
    speculation journal with the fork it opens and closes — lives in
    series_recovery, moved together so the family's calls stay inside
    one module. Each keeps a delegating method under its old name, so
    every caller, instance override and test seam is unchanged."""
    import capybase.series_recovery as seat
    for name in ("series_store_path", "consult_series_lineage",
                 "speculation_journal", "open_speculative_branch",
                 "close_speculative_branch", "maybe_adopt_counterfactual",
                 "series_recovery_decline", "series_recovery_disposition",
                 "maybe_run_counterfactual", "series_recovery_consider"):
        assert callable(getattr(seat, name)), name
        src = inspect.getsource(getattr(O.Orchestrator, "_" + name))
        assert f"{name}(self" in src and src.count("\n") <= 10, src


def test_new_modules_import_no_orchestrator_at_top_level():
    """The acyclicity law: concern modules never import orchestrator
    at module scope (the one sanctioned lazy edge is era_votes'
    whole_file_sides import, function-local)."""
    import re as _re
    for mod in SPLIT_MODULES:
        src = (REPO / f"src/capybase/{mod}.py").read_text()
        # strip docstrings crudely: only top-of-file import lines
        head = src.split('"""', 2)[-1]
        # imports before the first def/class are module-scope
        body_start = next(i for i, l in enumerate(src.split("\n"))
                          if l.startswith(("def ", "class ")))
        module_scope = [l for l in src.split("\n")[:body_start]
                        if l.startswith(("import ", "from "))]
        bad = [l for l in module_scope
               if "capybase.orchestrator" in l]
        assert not bad, (mod, bad)
