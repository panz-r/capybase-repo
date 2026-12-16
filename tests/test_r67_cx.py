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
        _C_HEADER_SUFFIXES, _CC_HEADER_SUFFIXES, CcsSyntaxValidator)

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
    # the narrowing set is the compile table's members
    assert _C_HEADER_SUFFIXES == tuple(sorted(_CC_HEADER_SUFFIXES))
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
