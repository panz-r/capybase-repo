"""The caller-context note's law extends past headers: an implementation
file's composition can change an API an unowned sibling calls, so the
model now sees the tree's call sites for .c/.cc/.cpp/.cxx conflicts too.
"""

from pathlib import Path

from capybase.conflict_model import (
    ConflictSide, ConflictUnit)


# ------------------------------------------------------- R98-a (0390)

def _mk_cpp_unit(path="src/function/function_binder.cpp"):
    region = ("void BindWindow(Binder &b, Expression &e);\n"
              "void BindWindow(Binder &b, WindowExpression &w);\n")
    S = lambda l, t: ConflictSide(label=l, text=t)  # noqa: E731
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="cpp",
        unit_id=f"{path}:1:0", unit_kind="text_marker_block",
        base=S("BASE", region),
        current=S("CURRENT_UPSTREAM_SIDE", region),
        replayed=S("REPLAYED_COMMIT_SIDE", region),
        original_worktree_text=region, marker_span=(0, 2),
        structural_metadata={})


class _GitStub:
    def __init__(self, hits):
        self.hits = hits

    def _run_ok(self, args, *, what=""):
        return self.hits


def test_r98a_impl_files_get_the_caller_note():
    """THE 0390 PIN: a .cpp conflict whose symbols are CALLED by an
    unowned sibling now carries the caller note at resolve time (the
    pre-R98-a note was header-only — the model composed the overload
    change blind to bind_window_expression.cpp's call)."""
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = _GitStub(
        "src/planner/binder/expression/bind_window_expression.cpp:237:"
        " auto b = BindWindow(binder, expr);\n")
    unit = _mk_cpp_unit()
    orch._stash_header_caller_note(unit.path, unit)
    note = unit.structural_metadata.get("header_caller_note")
    assert note and "bind_window_expression.cpp:237" in note
    assert "must keep these compiling" in note


def test_r98a_impl_files_with_no_cross_users_stay_silent():
    """A .cpp region whose symbols grep nothing outside the file
    carries no note (the bounded grep is a no-op, not noise)."""
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = _GitStub("")
    unit = _mk_cpp_unit()
    orch._stash_header_caller_note(unit.path, unit)
    assert "header_caller_note" not in unit.structural_metadata


def test_r98a_non_c_family_stays_out_of_scope():
    """The extension is c-family only (the grep machinery and globs
    are c-family-shaped); a php fixture carries no note."""
    from capybase.orchestrator import Orchestrator
    orch = Orchestrator.__new__(Orchestrator)
    orch.git = _GitStub("src/other.php:1: whatever\n")
    unit = _mk_cpp_unit(
        path="tests/Fixtures/object_with_value_transformer"
             ".stream.php")
    orch._stash_header_caller_note(unit.path, unit)
    assert "header_caller_note" not in unit.structural_metadata


_SRC = Path(__file__).resolve().parent.parent / "src" / "capybase"


def test_r98a_source_law_the_scope_and_the_suffixes():
    src = (_SRC / "orchestrator.py").read_text(encoding="utf-8")
    assert "_CALLER_NOTE_SOURCE_SUFFIXES = (".format() in src
    i = src.index("_CALLER_NOTE_SOURCE_SUFFIXES = (")
    assert '".cpp"' in src[i:i + 200]
    i_fn = src.index("def _stash_header_caller_note")
    body = src[i_fn:i_fn + 3000]
    assert "_CALLER_NOTE_SOURCE_SUFFIXES" in body
