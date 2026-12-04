"""The empty-side rule's stage-sides memo holds one step's entries.

The memo is keyed (step, path) and each entry holds three whole-file
texts and the region blocks. A reader looks up the current step's key
only, and every earlier step's entries stayed in it for the whole
session. They are dropped as a new step's first lookup comes in.
"""

from __future__ import annotations

from types import SimpleNamespace as NS


def test_the_memo_keeps_only_the_current_steps_entries(monkeypatch):
    import capybase.orchestrator as orch_mod
    from capybase.empty_side import EmptySideMixin

    asked: list = []

    def _sides(git, path):
        asked.append(path)
        return {"current": "int a;\n", "replayed": "int b;\n"}, "int base;\n"

    monkeypatch.setattr(orch_mod, "_true_stage_sides", _sides)
    stub = NS(step=1, git=None)
    a1 = EmptySideMixin._empty_side_stage_sides(stub, "a.c")
    b1 = EmptySideMixin._empty_side_stage_sides(stub, "b.c")
    assert set(stub._stage_sides_memo) == {(1, "a.c"), (1, "b.c")}
    # within the step nothing is computed twice
    assert EmptySideMixin._empty_side_stage_sides(stub, "a.c") is a1
    assert asked == ["a.c", "b.c"]

    stub.step = 2
    a2 = EmptySideMixin._empty_side_stage_sides(stub, "a.c")
    assert set(stub._stage_sides_memo) == {(2, "a.c")}     # step 1's are gone
    assert asked == ["a.c", "b.c", "a.c"]                  # asked afresh
    assert a2[0] == {"current": "int a;\n", "replayed": "int b;\n"}
