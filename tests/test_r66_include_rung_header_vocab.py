"""The include-vs-local rung's header vocabulary must be the validator's.

The rung adjudicates an ADDED ``#include`` with a hand-rolled suffix
tuple while the validator keeps its own vocabulary
(``_CC_HEADER_SUFFIXES``, compared on the LOWERED path suffix) — the two
already disagreed: ``.H`` (the whole-file vocabulary's extra member) and
``.inl``/``.tcc`` (the validator's) were invisible to the rung. A merge
adding such an include for a header whose definitions collide with
local ones was skipped; the rung declined ``no_collision`` where the
validator's vocabulary calls the file a header. Synthetic repo of the
same shape; no real project's text.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from capybase.orchestrator import _try_include_local_dedup


def _unit():
    from capybase.conflict_model import ConflictSide, ConflictUnit
    return ConflictUnit(
        session_id="s", step_index=0, path="t.cpp", language="cpp",
        conflict_type="UU", unit_id="t.cpp:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="x\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="x\n"),
        original_worktree_text="x\n", marker_span=(0, 0),
    )


@pytest.mark.parametrize("suffix", ["H", "inl", "tcc"])
def test_include_rung_uses_the_validator_header_vocabulary(
        tmp_path, monkeypatch, suffix):
    """The merge adds ``#include "dep/gadgets.<suffix>"`` AND defines the
    header's class locally; redefinition failures name the collision.
    The validator's vocabulary calls every suffix here a header, so the
    rung adjudicates the include and drops it, evidenced."""
    (tmp_path / "dep").mkdir()
    (tmp_path / "dep" / f"gadgets.{suffix}").write_text(
        "#pragma once\n"
        "class Widget {\n  int w();\n};\n")
    base = "int main() { return 0; }\n"
    buffer = ("#include \"dep/gadgets." + suffix + "\"\n"
              "class Widget {\n public:\n  int w();\n};\n"
              "int main() { return 0; }\n")
    import capybase.orchestrator as orch_mod
    import capybase.deterministic_rungs as rungs_mod
    monkeypatch.setattr(orch_mod, "_resolved_buffer",
                        lambda original, accepted: buffer)
    monkeypatch.setattr(rungs_mod, "_resolved_buffer",
                        lambda original, accepted: buffer)
    det, diag = _try_include_local_dedup(
        [SimpleNamespace(
            message="t.cpp:2:1: error: redefinition of 'Widget'")],
        "orig", [(_unit(), SimpleNamespace(resolved_text="x",
                                           candidate_id="t.cpp:1:0:llm"))],
        repo_root=str(tmp_path), base_text=base)
    assert det is not None and diag == "include_local"
    text = det[0][1].resolved_text
    assert f'#include "dep/gadgets.{suffix}"' not in text
    assert "class Widget" in text
