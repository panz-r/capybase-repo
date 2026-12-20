"""Pins for the round-67 review fixes owned by batch r67-cx.

One pin per card whose behaviour is observable; cards whose behaviour
tag is "none" are fixed by source inspection and carry no pin.
"""

from __future__ import annotations


def test_is_header_path_folds_the_suffix_case():
    """The extension law folds case where the catalog owns it — the map
    lowercases every key when it is built, so detect_language reads
    ``src/Foo.H`` as a C header — but the header predicate re-spelled
    the suffix test without the fold: ``Foo.H`` was a declaration home
    to the language map and a call site to the repair strategy."""
    from capybase.adapters.language import is_header_path
    from capybase.conflict_extractor import detect_language
    assert is_header_path("src/Foo.H") is True
    assert is_header_path("src/Foo.h") is True
    assert is_header_path("src/Foo.hpp") is True
    assert is_header_path("src/Foo.cpp") is False
    # the catalog's own fold, for the same path
    assert detect_language("src/Foo.H") == "c"


def test_the_header_seats_ask_the_catalog():
    """One header law. The catalog's predicate folds the suffix's case;
    the blind-CEGIS retry cap and the unit compile's suffix each carried a
    hand tuple with the five lower-case members and `.H` — so `Foo.HPP`
    was a header to the catalog and a call site to both. And the
    build-narrowing set carried four members where the compile tables
    carry six: with a target template configured, a conflict in `foo.inl`
    was narrowed to a target no Makefile carries, while the preflight
    called the file template-covered."""
    from types import SimpleNamespace as NS
    from capybase.adapters.language import is_header_path
    from capybase.orchestrator import Orchestrator, _unit_retry_budget
    from capybase.verification import (
        _CC_HEADER_SUFFIXES, _is_compile_table_header, CcsSyntaxValidator)

    # the retry cap: an upper-cased suffix takes the header's budget
    assert _unit_retry_budget("inc/Foo.HPP", 3) == (True, 1)
    assert _unit_retry_budget("inc/Foo.hpp", 3) == (True, 1)
    assert _unit_retry_budget("src/Foo.cpp", 3) == (False, 3)
    assert is_header_path("inc/Foo.hxx") is True     # what the hand seats held
    # the unit compile names the same file's header suffix
    v = CcsSyntaxValidator.__new__(CcsSyntaxValidator)
    v._unit_path = "inc/Foo.HPP"
    v._lang_is_cpp = True
    declared = NS(c_std="c11", cpp_std="c++17")      # the declared fields
    assert v._ccs_compile_flags(declared)[1] == ".hpp"     # a header's suffix
    v._unit_path = "src/a.cpp"
    assert v._ccs_compile_flags(declared)[1] == ".cpp"     # a source's own
    # the narrowing set is the compile table's members, read by one predicate
    assert {_is_compile_table_header("x" + s) for s in _CC_HEADER_SUFFIXES} == {True}
    assert _is_compile_table_header("src/a.cpp") is False
    # the gate's per-file build: the template narrows a source, never a header
    orch = object.__new__(Orchestrator)
    orch.config = NS(validation=NS(cc_build_target_template="make {stem}.o"))
    assert Orchestrator._resolve_per_file_build(orch, "src/a.c") == "make a.o"
    assert Orchestrator._resolve_per_file_build(orch, "inc/foo.inl") == ""
    assert Orchestrator._resolve_per_file_build(orch, "inc/foo.tcc") == ""


def test_the_preflight_narrows_no_header_the_tables_compile(tmp_path):
    """The preflight lists the files no compile command stands for. A
    source under a target template is covered; a header is not narrowed
    and needs its own command — `foo.inl` among them, as the compile
    tables have it."""
    from types import SimpleNamespace as NS
    from capybase.preflight import sources_without_compile_command
    config = NS(validation=NS(cc_build_command="",
                             cc_build_target_template="make {stem}.o"),
                tests=NS(pre_continue=""))
    git = NS(repo=str(tmp_path))
    assert sources_without_compile_command(
        git, config, ["src/a.c", "inc/foo.inl"]) == ["inc/foo.inl"]


def test_the_build_narrowing_folds_the_suffix_case(tmp_path):
    """A per-file build template narrows a source to its translation unit
    and never a header — a header is not compiled to an object. The
    narrowing read the suffix case-sensitively, where the catalog and
    the compile tables' attribution seats fold it: `inc/Foo.HPP` was a
    header to both and a source to the narrowing, so it was narrowed to
    a target no Makefile carries and the rebase preflight called it
    covered. The suffix folds at the narrowing too."""
    from types import SimpleNamespace as NS

    from capybase.preflight import sources_without_compile_command
    from capybase.verification import _template_build_command

    template = "make {stem}.o"
    for header in ("inc/Foo.HPP", "inc/foo.h", "x.INL", "y.Tcc"):
        assert _template_build_command(template, header) is None, header
    # a source narrows whatever its case
    assert _template_build_command(template, "src/Main.CPP") == "make Main.o"
    assert _template_build_command(template, "src/a.c") == "make a.o"
    # a template that does not format is None, an attribute access included
    assert _template_build_command("make {stem.o}", "src/vdbe.c") is None
    # the preflight: an upper-cased header with only a template is uncovered
    config = NS(validation=NS(cc_build_command="",
                             cc_build_target_template=template),
                tests=NS(pre_continue=""))
    assert sources_without_compile_command(
        NS(repo=str(tmp_path)), config,
        ["src/Main.CPP", "inc/Foo.HPP"]) == ["inc/Foo.HPP"]


def test_an_hxx_path_names_the_language_its_headers_belong_to():
    """`.hxx` was a declaration home to the header predicate and to the
    seats that had held it in hand tuples, and no language's extension
    in the catalog: a conflict in an `.hxx` file was verified as text,
    outside the C++ gate and the compile-command law, while two seats
    compensated for the lack with suffix lists of their own. It is a
    C++ header's suffix; the catalog names it under C++."""
    from capybase.adapters.language import (
        EXTENSION_TO_LANGUAGE, is_header_path)
    from capybase.conflict_extractor import detect_language
    from capybase.langs import is_c_family

    assert detect_language("inc/a.hxx") == "cpp"
    assert is_header_path("inc/a.hxx") is True
    assert is_c_family(detect_language("inc/a.hxx")) is True
    assert EXTENSION_TO_LANGUAGE[".hxx"] == "cpp"
    assert detect_language("inc/A.HXX") == "cpp"       # the catalog's fold
