"""THE INVESTIGATION BRIEF as prompt data, and the builder that carries
it: the brief renders inside the data block as ADVISORY text, never
appended after the rules; an empty brief leaves the prompt byte-identical;
and the context builder's investigator call is best-effort — every fault
degrades to "" (the prompt unchanged).

The unit fixtures here are shared with the central investigator's tests.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from capybase.conflict_model import ContextBundle
from capybase.context_builder import ResolveContextBuilder
from capybase.resolution_engine import build_resolve_prompt



@dataclass
class _Side:
    text: str = ""


@dataclass
class _Unit:
    path: str = "src/old/factory.cpp"
    replayed: _Side = field(default_factory=_Side)
    current: _Side = field(default_factory=_Side)
    base: _Side = field(default_factory=_Side)
    id: str = "u1"
    language: str = "cpp"
    original_worktree_text: str = ""
    marker_span: tuple = (0, 2)
    structural_metadata: dict = field(default_factory=dict)
    unit_kind: str = "code"
    enclosing_symbol: str = ""


SEAT_REPO = {
    "src/old/factory.cpp":
        "void TransformerFactory::Transform(Token &t) {\n  old(t);\n}\n",
    "src/new/passes.cpp":
        "void OptimizerPass::Transform(Token &t, int depth) {\n"
        "  evolve(t, depth);\n}\n",
    "src/caller/user.cpp":
        "void run(TransformerFactory &f, Token &t) {\n  f.Transform(t);\n}\n",
}


@pytest.fixture()
def repo(tmp_path):
    for rel, text in SEAT_REPO.items():
        p = tmp_path / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    return tmp_path


def _unit_with_move():
    return _Unit(replayed=_Side(
        "void OptimizerPass::Transform(Token &t, int depth) {\n"
        "  evolve(t, depth);\n}\n"))


class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, event, payload, **kw):
        self.events.append((event, payload))


def _bundle(brief: str) -> ContextBundle:
    return ContextBundle(primary_text="ctx", investigation_brief=brief)


def _real_unit():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=0, path="src/old/factory.cpp",
        unit_id="u1", language="cpp",
        base=ConflictSide(label="BASE", text="base"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="void f() {\n}\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=(
            "void OptimizerPass::Transform(Token &t, int depth) {\n}\n")),
        original_worktree_text="a\nb\nc\n", marker_span=(0, 2))


def test_prompt_renders_the_brief_as_advisory_data():
    unit = _real_unit()
    prompt_with = build_resolve_prompt(unit, _bundle(
        "OBJECTIVE: Adapt uses of Transform\nPROPOSALS: ..."))
    assert "OBJECTIVE: Adapt uses of Transform" in prompt_with
    # ordering: the brief is prompt DATA (inside the data block, before
    # the output contract), never appended after the rules
    assert prompt_with.index("OBJECTIVE: Adapt uses") < prompt_with.index(
        "REPLAYED_COMMIT_SIDE")


def test_prompt_without_brief_is_byte_identical():
    unit = _real_unit()
    a = build_resolve_prompt(unit, _bundle(""))
    from capybase.conflict_model import ContextBundle as CB
    b = build_resolve_prompt(unit, CB(primary_text="ctx"))
    assert a == b


def test_builder_wires_the_investigator_best_effort(repo):
    unit = _unit_with_move()
    unit.original_worktree_text = "line\nline\nline\n"
    boom = RuntimeError("endpoint on fire")

    def _investigator(u):
        raise boom

    def _ok(u):
        return "OBJECTIVE: x"

    built_boom = ResolveContextBuilder(2, investigator=_investigator).build(unit)
    assert built_boom.investigation_brief == ""  # never fatal
    built_ok = ResolveContextBuilder(2, investigator=_ok).build(unit)
    assert built_ok.investigation_brief == "OBJECTIVE: x"
    plain = ResolveContextBuilder(2).build(unit)
    assert plain.investigation_brief == ""
