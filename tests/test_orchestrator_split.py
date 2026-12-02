"""RF-811: the orchestrator split's own contract pins.

The decomposition (stages 1-5) moved ~7,300 lines verbatim into 17
concern modules. These pins hold the split's structural laws:
re-export identity (the compatibility surface), the monkeypatch-seam
law (a patch on capybase.orchestrator.<name> intercepts orchestrator
call sites), and the headroom tripwire.
"""

from __future__ import annotations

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


def test_seam_name_module_side_callsites_are_the_recorded_map():
    """The split review's F3 guard: moved names with an established
    monkeypatch seam have module-side call sites (outside
    orchestrator.py) that a patch on capybase.orchestrator.<name>
    cannot intercept. The CURRENT map is recorded here; a new
    module-side call site appearing (a future extraction or edit)
    fails this pin and forces the co-moved-caller audit: either
    dual-patch the driving test or route the site through
    orchestrator's globals (the era_votes/reporting seam-note form).
    """
    import re
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent / "src" / "capybase"
    #: seam name -> modules (besides orchestrator.py) with call sites,
    #: each with its disposition at the time of the split review.
    recorded = {
        # dual-patched by test_block_dedup_s28 (rung side) + the
        # orchestrator surface (class side); cross_unit/jury_pipeline/
        # whole_file_sides/interactive sites are driver-free today.
        "_resolved_buffer": {"deterministic_rungs", "cross_unit",
                             "whole_file_sides", "interactive",
                             "jury_pipeline", "marker_sides"},
        # dual-patched by test_full_file_context (portfolio internal).
        "_whole_file_side_candidates": {"whole_file_sides"},
        # the era seam routes through orchestrator globals (F1 fix) —
        # era_votes itself holds the routed call, no bare call site.
        "_true_stage_sides": set(),
        # reporting's site routes through orchestrator globals (F2).
        "_run_shadows": set(),
    }
    for name, mods in recorded.items():
        found = set()
        for f in root.glob("*.py"):
            if f.name == "orchestrator.py":
                continue
            text = f.read_text()
            # bare-Name calls only: an attribute-routed call
            # (_orch_mod.<name>) resolves through orchestrator's
            # globals by construction — the sanctioned seam form, not
            # a bypass.
            calls = len(re.findall(
                r"(?<![.\w])" + re.escape(name) + r"\(", text))
            defs = len(re.findall(r"def " + re.escape(name) + r"\(", text))
            if calls - defs > 0:
                found.add(f.stem)
        unexpected = found - mods
        assert not unexpected, (
            f"{name} gained module-side call sites beyond the recorded "
            f"map ({sorted(unexpected)}); run the co-moved-caller "
            f"audit — dual-patch the driving test or route through "
            f"orchestrator globals, then update this map")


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
