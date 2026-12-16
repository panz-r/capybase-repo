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
UNLOADED_NAMES: set[str] = {
    # the never-sent whole-side repair prompt: its compat re-export in
    # the orchestrator's import is gone; the builder stays in its own
    # module for its tests, with no production loader
    "capybase.adjudication_prompts._whole_side_repair_prompt_single",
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


# ---------------------------------------------------------------------------
# The import census: one binding time per name.
# ---------------------------------------------------------------------------

def _imported_pairs(stmt: ast.stmt) -> list[tuple[str, str]]:
    """(bound name, imported target) for an Import/ImportFrom."""
    out: list[tuple[str, str]] = []
    if isinstance(stmt, ast.Import):
        for alias in stmt.names:
            out.append((alias.asname or alias.name.split(".")[0], alias.name))
    elif isinstance(stmt, ast.ImportFrom):
        for alias in stmt.names:
            if alias.name == "*":
                continue
            target = f"{stmt.module}.{alias.name}" if stmt.module else alias.name
            out.append((alias.asname or alias.name, target))
    return out


def _scoped_statements(tree: ast.Module):
    """Every statement with whether a function or lambda encloses it.

    A class body alone does not count as enclosing: a bare import there
    binds on the class, not in the module namespace."""
    def walk(node, in_function, in_class):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef,
                                  ast.Lambda)):
                yield from walk(child, True, in_class)
            elif isinstance(child, ast.ClassDef):
                yield from walk(child, in_function, True)
            else:
                yield child, in_function, in_class
                yield from walk(child, in_function, in_class)
    yield from walk(tree, False, False)


def _double_bound_names() -> tuple[list[str], list[str]]:
    """Names with two binding times in one package module.

    A function-level import of a name the module binds at module level
    is either a redundant statement or a late-binding seam the
    module-level import defeats; either way the name has two binding
    times. The same holds for a module that imports one target twice at
    module level (two spellings of one name)."""
    dups: list[str] = []
    reimports: list[str] = []
    for path, tree in _trees().items():
        if not path.is_relative_to(_PKG):
            continue
        rel = path.relative_to(_PKG)
        stmts = list(_scoped_statements(tree))
        # Module-level bindings first, over the WHOLE file in file
        # order: a one-pass walk only caught a function-level import of
        # a name the module bound EARLIER — one bound later in the file
        # read as clean where it stood.
        module_level: dict[str, str] = {}
        for stmt, in_function, in_class in stmts:
            if in_function or in_class:
                continue
            if not isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue
            for name, target in _imported_pairs(stmt):
                if module_level.get(name) == target:
                    dups.append(
                        f"{rel}:{stmt.lineno} binds {name} from "
                        f"{target} again (first bound at module "
                        f"level earlier in the module)")
                module_level.setdefault(name, target)
        for stmt, in_function, in_class in stmts:
            if not in_function:
                continue
            if not isinstance(stmt, (ast.Import, ast.ImportFrom)):
                continue
            for name, target in _imported_pairs(stmt):
                if name in module_level:
                    reimports.append(
                        f"{rel}:{stmt.lineno} re-imports {name} "
                        f"(module level binds it from "
                        f"{module_level[name]})")
    return dups, reimports


def test_no_name_has_two_binding_times():
    """A name is imported once per module. A function-level statement
    never imports a name its module binds at module level, and
    no module binds one name from one target twice — the tree cannot
    drift back to a second spelling of either shape."""
    dups, reimports = _double_bound_names()
    assert not dups and not reimports, (
        f"module-level duplicate imports: {dups}; "
        f"function-level imports of module-bound names: {reimports}")


def test_re_is_read_by_its_own_name():
    """The standard ``re`` is bound once per module, as ``re``. An aliased
    reimport — ``import re as _re`` — makes a reader check whether the
    short name is something other than ``re``, and the double-binding
    census above reads the alias as a binding of the short name, so the
    spelling stood in module after module while every census passed. Two
    passes converted the modules they were pointed at and each left the
    rest; this census is what points at the rest."""
    aliased = sorted(
        f"{path.relative_to(_ROOT)}:{node.lineno}"
        for path, tree in _trees().items()
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
        if alias.name == "re" and alias.asname not in (None, "re"))
    assert aliased == [], aliased
