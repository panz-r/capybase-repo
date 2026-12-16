"""THE DECLARED-DEFAULT CENSUS: a declared field reads without a fallback.

The forbidden set is DERIVED from the two declarations — the engine's
``ValidationConfig`` mirror (verification.py, its annotations) and the
pydantic config section (config.py, its ``model_fields``) — so a field
added to either twin joins this census and a new fallback literal on a
declared field cannot arrive unannounced. A ``getattr(receiver, "field",
<literal>)`` on such a name is a second, contradicting spelling of the
declaration's default: an auditor of "what is the default" gets two
answers. This pin finds the seats once, by AST over every ``getattr``
call in ``src/`` and ``scripts/``. The receivers that are genuinely
foreign — the name may be absent on them, and the getattr is
load-bearing — are named here with the reason.
"""
from __future__ import annotations

import ast
from pathlib import Path

import capybase

_ROOT = Path(capybase.__file__).resolve().parent.parent.parent
_SRC = _ROOT / "src"


def _mirror_declared_fields() -> frozenset[str]:
    """Names the engine's ValidationConfig mirror declares (annotations)."""
    tree = ast.parse(
        (_SRC / "capybase" / "verification.py").read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "ValidationConfig":
            return frozenset(
                stmt.target.id for stmt in node.body
                if isinstance(stmt, ast.AnnAssign)
                and isinstance(stmt.target, ast.Name))
    raise AssertionError("the engine's ValidationConfig mirror is missing")


def _section_declared_fields() -> frozenset[str]:
    """Names the pydantic ValidationConfig section declares (model_fields)."""
    from capybase.config import ValidationConfig as Section

    return frozenset(Section.model_fields)


DECLARED_FIELDS = _mirror_declared_fields() | _section_declared_fields()

# (file, receiver, field) where the name may be genuinely absent.
FOREIGN_RECEIVERS = {
    # The pydantic twin dropped enable_verifier_model (the critic's
    # activation moved to [features] llm_critic; the mirror keeps the
    # seeded copy): a config that is the section genuinely lacks the
    # name, and the default True is the documented "no opinion".
    ("src/capybase/verification.py", "cfg", "enable_verifier_model"),
    # The mirror twin has no cc_build_target_template field; the
    # orchestrator attaches it onto the mirror only when the section's
    # value is non-empty, so a mirror-built engine genuinely lacks it.
    ("src/capybase/verification.py", "self.config", "cc_build_target_template"),
    # The receiver is getattr(orch.config, "validation", None) and may be
    # None outright; both getattrs are that guard.
    ("src/capybase/takeover.py", "_rv", "resurrection_min_block_lines"),
    ("src/capybase/takeover.py", "_rv", "resurrection_min_similarity"),
}


def _field_names(node: ast.expr) -> set[str]:
    """The field names a getattr's second argument can name: a constant,
    or both arms of a conditional. A name the census cannot choose
    between is still named — two seats read a mirror field through a
    conditional name and stood outside the census that exists for
    exactly them."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return {node.value}
    if isinstance(node, ast.IfExp):
        return _field_names(node.body) | _field_names(node.orelse)
    return set()


def _violations() -> list[str]:
    """Every getattr-with-fallback on a declared field, as file:line text."""
    out: list[str] = []
    files = sorted(_SRC.rglob("*.py")) + sorted((_ROOT / "scripts").rglob("*.py"))
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "getattr"
                    and len(node.args) >= 3):
                continue
            named = sorted(_field_names(node.args[1]) & DECLARED_FIELDS)
            if not named:
                continue
            receiver = ast.unparse(node.args[0])
            rel = path.relative_to(_ROOT).as_posix()
            if all((rel, receiver, name) in FOREIGN_RECEIVERS
                   for name in named):
                continue
            out.append(
                f"{rel}:{node.lineno}: getattr({receiver}, "
                f"{'|'.join(repr(n) for n in named)}, ...) — the field "
                f"is declared")
    return out


def test_no_getattr_fallback_on_a_declared_config_field():
    assert _violations() == []
