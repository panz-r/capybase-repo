"""THE DECLARED-DEFAULT CENSUS: a declared field reads without a fallback.

Every field named below is DECLARED on its receiver — the engine's
``ValidationConfig`` mirror (verification.py) or a pydantic config section
(config.py) — so the attribute cannot be absent on a live config and a
``getattr(receiver, "field", <literal>)`` is a second, contradicting
spelling of the declaration's default: an auditor of "what is the default"
gets two answers. This pin derives the seats once, by AST over every
``getattr`` call in ``src/`` and ``scripts/``, so a new fallback literal on
a declared field cannot arrive unannounced. The receivers that are
genuinely foreign — the name may be absent on them, and the getattr is
load-bearing — are named here with the reason.
"""
from __future__ import annotations

import ast
from pathlib import Path

import capybase

_ROOT = Path(capybase.__file__).resolve().parent.parent.parent
_SRC = _ROOT / "src"

# Fields declared on the receiver every live caller passes: the engine's
# ValidationConfig mirror or a pydantic config section.
DECLARED_FIELDS = frozenset({
    "verifier_severity",
    "code_smell_severity",
    "clippy_severity",
    "require_syntax_if_supported",
    "enable_syntax_preflight",
    "enable_wholesale_winner_floor",
    "required",
    "model",
})

# (file, receiver, field) where the name may be genuinely absent.
FOREIGN_RECEIVERS = {
    # Duck-typed embedder client: the Protocol's model field may be absent
    # (a wrapper client keys "" through the config chain instead), and the
    # wrapper's config itself is an optional getattr.
    ("src/capybase/memory/retriever.py", "self.client", "model"),
    ("src/capybase/memory/retriever.py",
     "getattr(self.client, 'config', None)", "model"),
    # Best-effort read of a config that may be None and declares neither
    # name on either config class (model | model_name).
    ("src/capybase/verification.py", "cfg", "model"),
    # ResolvedProvider.profile is Optional — the profile may be unset.
    ("src/capybase/provider_config.py", "resolved.profile", "model"),
}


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
                    and len(node.args) >= 3
                    and isinstance(node.args[1], ast.Constant)
                    and node.args[1].value in DECLARED_FIELDS):
                continue
            receiver = ast.unparse(node.args[0])
            rel = path.relative_to(_ROOT).as_posix()
            if (rel, receiver, node.args[1].value) in FOREIGN_RECEIVERS:
                continue
            out.append(
                f"{rel}:{node.lineno}: getattr({receiver}, "
                f"{node.args[1].value!r}, ...) — the field is declared")
    return out


def test_no_getattr_fallback_on_a_declared_config_field():
    assert _violations() == []
