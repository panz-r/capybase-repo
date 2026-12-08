"""THE WIRING CENSUS: what nothing imports does not come back.

A module of the package that no file of ``src/`` or ``scripts/`` imports is
code no run can reach. A top-level function or class that no file references
outside its own definition is the same thing a level down. The tree carried
fifteen such modules, and a set of such names, across several rounds — each
round deriving the list again. This pin derives it once, by AST over every
import form, the console entry point, and the string a getattr names: a new
one cannot arrive unannounced, and the names that still stand are named here.
"""
from __future__ import annotations

import ast
import tomllib
from functools import cache
from pathlib import Path

import capybase

_ROOT = Path(capybase.__file__).resolve().parent.parent.parent
_SRC = _ROOT / "src"
_PKG = _SRC / "capybase"


@cache
def _trees() -> dict[Path, ast.Module]:
    """Every module of the package and every script, parsed once."""
    files = sorted(_SRC.rglob("*.py")) + sorted((_ROOT / "scripts").rglob("*.py"))
    return {f: ast.parse(f.read_text(encoding="utf-8")) for f in files}


def _module_name(path: Path) -> str:
    parts = list(path.relative_to(_SRC).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _imports_of(tree: ast.AST, package: tuple[str, ...], modules: set[str]) -> set[str]:
    """Every module ``tree`` imports, in every import form."""
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                out.update(".".join(parts[:i]) for i in range(1, len(parts) + 1))
        elif isinstance(node, ast.ImportFrom):
            anchor = package[:len(package) - (node.level - 1)] if node.level else ()
            base = ".".join(anchor + ((node.module,) if node.module else ()))
            if base:
                out.add(base)
            for alias in node.names:
                if f"{base}.{alias.name}" in modules:
                    out.add(f"{base}.{alias.name}")
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) \
                and node.value in modules:
            out.add(node.value)
    return out


def _loaded_modules() -> tuple[set[str], set[str]]:
    modules = {_module_name(p) for p in _PKG.rglob("*.py")}
    loaded: set[str] = set()
    for path, tree in _trees().items():
        under_src = path.relative_to(_ROOT / "src").parts[:-1] \
            if path.is_relative_to(_SRC) else ()
        loaded |= _imports_of(tree, under_src, modules)
    # the console entry point, and ``python -m``, load their module; a
    # package's __init__ loads with its first submodule
    project = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    for target in project.get("project", {}).get("scripts", {}).values():
        loaded.add(target.split(":")[0])
    for name in list(loaded):
        parts = name.split(".")
        loaded.update(".".join(parts[:i]) for i in range(1, len(parts)))
    return modules, loaded


def test_no_module_is_imported_by_nothing():
    """A module nothing imports is code no run can reach. Fifteen stood,
    tests only, across rounds: the list was derived per round and left to
    the next. The census is the pin now — none returns."""
    modules, loaded = _loaded_modules()
    unwired = sorted(
        m for m in modules
        if m != "capybase" and not m.endswith(".__main__") and m not in loaded)
    assert unwired == [], (
        f"imported by nothing in src/ or scripts/: {unwired}")

#: The getattr family: a string one of them names is a load of that name.
_GETATTR_FAMILY = frozenset({"getattr", "hasattr", "setattr", "delattr"})
_DEFINITION = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _references(node: ast.AST, own: str | None, into: set[str]) -> None:
    """Collect the names ``node`` references: a load, an attribute, an
    import alias, or the string a getattr family call names. A reference
    to ``own`` — the top-level definition this site sits in — loads
    nothing of itself (a recursion)."""
    if isinstance(node, ast.Name):
        if node.id != own:
            into.add(node.id)
    elif isinstance(node, ast.Attribute):
        if node.attr != own:
            into.add(node.attr)
    elif isinstance(node, ast.alias):
        into.add(node.name.split(".")[-1])
        if node.asname:
            into.add(node.asname)
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
            and node.func.id in _GETATTR_FAMILY and len(node.args) >= 2 \
            and isinstance(node.args[1], ast.Constant) \
            and isinstance(node.args[1].value, str) \
            and node.args[1].value != own:
        into.add(node.args[1].value)
    for child in ast.iter_child_nodes(node):
        _references(child, own, into)


def _unloaded_names() -> set[str]:
    """Every top-level function and class of the package that no file of
    ``src/`` or ``scripts/`` references outside its own definition."""
    definitions: dict[str, list[Path]] = {}
    referenced: set[str] = set()
    for path, tree in _trees().items():
        for top in tree.body:
            own = top.name if isinstance(top, _DEFINITION) else None
            if own is not None and path.is_relative_to(_PKG):
                definitions.setdefault(own, []).append(path)
            _references(top, own, referenced)
    return {
        f"{_module_name(path)}.{name}"
        for name, paths in definitions.items() if name not in referenced
        for path in paths}


#: The top-level names no file of ``src/`` or ``scripts/`` loads. Tests
#: call them, or nothing does (marked). A name removed from the tree
#: leaves this set; a name that arrives unloaded fails the pin until it
#: is removed or named here — where its reason stands beside it.
UNLOADED_NAMES = {
    "capybase.adapters.docstring_parser.enumerate_function_signatures",
    "capybase.adapters.structural.detect_cross_file_moves",
    "capybase.attribution.backward_dependency_path",
    "capybase.calibration_design.full_factorial",
    "capybase.calibration_design.select_best_point",
    "capybase.calibration_priors.derive_priors",
    "capybase.calibration_priors.save_priors",
    "capybase.causal_validation.new_diagnostics_only",
    "capybase.causal_validation.parse_diagnostics",
    "capybase.comment_claims.parse_atomized_claims",
    "capybase.comment_reconciler.flight_key",
    "capybase.comment_reconciler.select_comment_frontier",
    "capybase.continuity.downstream_continuity",
    "capybase.critic_dedup._critic_warning",  # no test, no caller
    "capybase.fingerprints.diagnostic_identity",
    "capybase.fingerprints.toolchain_join",
    "capybase.hypothesis._contradicts",
    "capybase.investigation.investigation_seat",
    "capybase.investigation.investigation_seat_revise",
    "capybase.investigation.symbol_from_lines",
    # no test, no caller: nothing raises or catches it
    "capybase.jury_enforce.EnforcementError",
    "capybase.keyed_collection.shadow_compare",
    "capybase.ladder.SemanticLadder",
    "capybase.model_probes.build_proposal_prompt",
    "capybase.model_probes.parse_proposals",
    "capybase.model_probes.proposals_to_probes",
    "capybase.observation.acquire_discriminating",
    "capybase.plan_adapt.gather_adaptations",
    "capybase.plan_fabric_adapter.provider_axis",
    "capybase.plan_simulate.simulate_plan",
    # a shadow candidate whose registration, register_shadow below, is
    # itself unloaded
    "capybase.policies.PlannerStrictPolicy",
    "capybase.policies.register_shadow",
    "capybase.policies.unregister_shadow",
    "capybase.provenance.is_valid",
    "capybase.quality.compare_scores",
    "capybase.repair_task.parse_transform_response",
    "capybase.resolution_engine._shape_hint_block",
    "capybase.resolution_engine.build_retry_prompt",
    "capybase.resurrection.scan_step",
    "capybase.rewind_replay.check_expected_stages",
    "capybase.rewind_replay.rewind_round_trip",
    "capybase.routing_features.post_candidate_features",
    "capybase.routing_features.pre_candidate_features",
    "capybase.routing_features.require_phase",
    "capybase.runlock.write_lock",
    "capybase.semantic_enforcement.load_enforcement_decision",
    "capybase.semantic_probes.generate_probes",
    "capybase.semantic_probes.rank_probes",
    "capybase.semantic_shadow.shadow_summary",
    "capybase.series_lineage.verify_series_lineage",
    "capybase.series_plan.LineageStore",
    "capybase.series_plan.SeriesProjection",
    # held up only by a module the removal took; threads two private
    # keywords through the live correlate_site
    "capybase.sibling_evidence.correlate_sites",
    "capybase.signature_repair.find_declaration_line",
    "capybase.stats.hodges_lehmann",
    "capybase.stats.huber_loss",
    "capybase.stats.trimmed_ks",
    "capybase.structural_resolver._find_subsequence",  # no test, no caller
    "capybase.structural_resolver._token_change_ops",
    "capybase.tier_a.load_tier_a",
    "capybase.verification._structural_validate",
}


def test_the_names_nothing_loads_are_the_named_ones():
    """A function or class nothing loads is the unwired module one level
    down. The set stands named: one that arrives unannounced fails, and
    one that is named but loaded or gone fails too — the set says what
    the tree holds, no more."""
    unloaded = _unloaded_names()
    assert unloaded == UNLOADED_NAMES, (
        f"unloaded and unnamed: {sorted(unloaded - UNLOADED_NAMES)}; "
        f"named but loaded or gone: {sorted(UNLOADED_NAMES - unloaded)}")
