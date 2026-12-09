"""RR15-32: structural_metadata's None-tolerant read sites and the
polyglot import extractor.

The ConflictUnit model normalizes ``structural_metadata`` None -> {}
(RR15-16's field validator), so None cannot ride a CONSTRUCTED unit —
but plain attribute assignment skips validation entirely (pydantic
validates construction, not mutation), and the four context-builder
read sites crashed with AttributeError on exactly that state
(live-probed pre-fix through ``ResolveContextBuilder.build``,
``_build_commit_intent_block``, ``_sibling_spans``, and
``_enclosing_name``). The sites now take the None the same way the
model does.

The import extractor leg: it spoke only Rust (``use``), leaving
Python/``from``, C/C++ ``#include``, and Go/TS/Java ``import`` lines
invisible to the duplicate-import guard that exists to prevent them —
a polyglot pipeline that was blind to every language but one.
"""

from __future__ import annotations

from types import SimpleNamespace as NS

from capybase.conflict_model import ConflictUnit
from capybase.context_builder import (
    ResolveContextBuilder,
    _enclosing_name,
    _extract_existing_imports,
    _sibling_spans,
)


def _unit_with_none_metadata() -> ConflictUnit:
    """A REAL ConflictUnit with None injected the one way it can still
    arrive: post-construction attribute assignment (no
    validate_assignment — mutation skips the RR15-16 validator)."""
    u = ConflictUnit.model_construct(
        path="a.py", language="python", unit_kind="hunk",
        base=NS(text="", label="BASE"),
        current=NS(text="", label="CURRENT_UPSTREAM_SIDE"),
        replayed=NS(text="", label="REPLAYED_COMMIT_SIDE"),
        original_worktree_text="import os\n", marker_span=(0, 1),
        enclosing_symbol="def foo", structural_metadata={},
        session_id="s", step_index=0, unit_id="u0",
    )
    u.structural_metadata = None  # the unvalidated mutation
    assert u.structural_metadata is None
    return u


def test_rr15_32_build_tolerates_none_metadata():
    """The head victim: build() read meta.get(...) before any guard —
    AttributeError aborted prompt synthesis for the whole unit."""
    u = _unit_with_none_metadata()
    bundle = ResolveContextBuilder().build(u)
    assert bundle is not None  # the turn survives


def test_rr15_32_sibling_spans_none_metadata():
    # pre-fix: AttributeError; post-fix: no siblings, no crash
    assert _sibling_spans(_unit_with_none_metadata()) == []


def test_rr15_32_enclosing_name_falls_back_to_symbol():
    """None metadata must fall back to unit.enclosing_symbol — the
    fallback is the FEATURE here, not just crash avoidance."""
    assert _enclosing_name(_unit_with_none_metadata()) == "foo"


def test_rr15_32_commit_intent_block_none_metadata():
    """Site 726 sits AFTER the enabled/history guard — an enabled
    builder with a None-metadata unit must see 'no oid' and return '',
    not crash."""
    b = ResolveContextBuilder(commit_intent_enabled=True,
                              history_service=object())
    assert b._build_commit_intent_block(_unit_with_none_metadata()) == ""


def test_rr15_32_dict_metadata_still_read():
    """Controls: populated metadata behaves exactly as before."""
    u = ConflictUnit.model_construct(
        structural_metadata={
            "sibling_units": [
                {"unit_id": "other", "marker_span": [5, 9]},
                {"unit_id": "u0", "marker_span": [0, 1]},  # self: skipped
            ],
            "enclosing_node_signature": "fn bar",
        },
        unit_id="u0", enclosing_symbol="def foo",
    )
    assert _sibling_spans(u) == [(5, 9)]
    assert _enclosing_name(u) == "bar"


def test_rr15_32_import_extractor_polyglot():
    """The extractor leg: every adapter language's import forms are
    surfaced (pre-fix only the Rust line survived)."""
    text = (
        "import os\n"
        "from collections import OrderedDict\n"
        "#include <stdio.h>\n"
        '#include "local.h"\n'
        'import "fmt"\n'                      # Go single-line
        "import React from 'react'\n"         # TS/JS
        "use std::io;\n"                      # Rust
        "pub use crate::x;\n"
    )
    got = _extract_existing_imports(text)
    for want in ("import os", "from collections import OrderedDict",
                 "#include <stdio.h>", '#include "local.h"',
                 'import "fmt"', "import React from 'react'",
                 "use std::io;", "pub use crate::x;"):
        assert want in got, want


def test_rr15_32_import_extractor_contract_unchanged():
    """The dedup + 30-cap + comment-exclusion contract survives the
    polyglot extension."""
    dup = "import os\nimport os\nimport os\n"
    assert _extract_existing_imports(dup) == ["import os"]
    # a comment marker leads the line — never an import
    assert _extract_existing_imports("// use x;\n# import y\n") == []
    assert _extract_existing_imports("") == []
    many = [f"import m{i}" for i in range(50)]
    assert len(_extract_existing_imports("\n".join(many))) == 30


def test_rr17_24_docstrings_and_block_comments_are_not_import_sites():
    """RR17-24 (fails pre-fix): the bare opener-prefix scan read
    EXAMPLE imports out of prose — a module docstring's "from legacy
    import X" reached the model as an active import, and a long
    example block could spend the 30-entry quota before the file's
    real header. Docstrings (per-quote parity toggle, so a same-line
    open+close nets out) and /* */ blocks are masked; '#' stays a
    python comment opener while '#include' remains a C import."""
    # the report's victim: docstring examples masked, real import kept
    doc = (
        '"""\n'
        "Example:\n"
        "    from fake_module import fake_func\n"
        "    import deprecated_module\n"
        '"""\n'
        "import real_module\n")
    got = _extract_existing_imports(doc)
    assert got == ["import real_module"]        # pre-fix: 3 entries

    # same-line open+close: the toggle nets out, nothing leaks
    one = '"""from a import b"""\nimport real2\n'
    assert _extract_existing_imports(one) == ["import real2"]

    # a C block comment's #include example is masked
    c = ("/* legacy:\n"
         "   #include <gone.h>\n"
         "*/\n"
         "#include <real.h>\n")
    assert _extract_existing_imports(c) == ["#include <real.h>"]

    # the quota leg: 35 docstring examples spend nothing
    quota = '"""\n'
    for i in range(35):
        quota += f"    from ex{i} import f{i}\n"
    quota += '"""\nimport the_real_one\n'
    assert _extract_existing_imports(quota) == ["import the_real_one"]


def test_rr20_77_duck_typed_sides_build_the_same_way():
    """RR20-77, calibrated (fails pre-fix at the crash legs): the
    claimed PRODUCTION crash is unconstructible — ConflictUnit.base
    and ConflictSide.text are required non-optional pydantic fields
    (base=None and text=None both raise ValidationError; the legal
    AA shape carries EMPTY base text and builds fine). But build()
    already tolerates the UNVALIDATED seam by its own RR15-32
    doctrine (model_construct/mutation skip the guarantees — this
    suite itself feeds SimpleNamespace sides through build), and the
    three side reads were the one unguarded leg of that seam: a
    model_construct unit with base=None crashed at the side reads,
    and a retriever-bearing builder crashed at the query join."""
    from types import SimpleNamespace as NS
    # leg 1: base=None through the RR15-32 seam (model_construct)
    u = ConflictUnit.model_construct(
        path="a.py", language="python", unit_kind="hunk",
        base=None,
        current=NS(text="cur", label="CURRENT_UPSTREAM_SIDE"),
        replayed=NS(text="rep", label="REPLAYED_COMMIT_SIDE"),
        original_worktree_text="x\n", marker_span=(0, 1),
        enclosing_symbol=None, structural_metadata={},
        session_id="s", step_index=0, unit_id="u0",
    )
    bundle = ResolveContextBuilder().build(u)
    assert isinstance(bundle.primary_text, str)
    # leg 2: a side object with NO text attribute at all
    u2 = ConflictUnit.model_construct(
        path="a.py", language="python", unit_kind="hunk",
        base=NS(label="BASE"),
        current=NS(text="c", label="CURRENT_UPSTREAM_SIDE"),
        replayed=NS(text="r", label="REPLAYED_COMMIT_SIDE"),
        original_worktree_text="x\n", marker_span=(0, 1),
        enclosing_symbol=None, structural_metadata={},
        session_id="s", step_index=0, unit_id="u1",
    )
    b2 = ResolveContextBuilder().build(u2)
    assert isinstance(b2.primary_text, str)
    # control: the legal AA shape (validated, EMPTY base text) is
    # unchanged — identity on every production unit
    from capybase.conflict_model import ConflictSide
    aa = ConflictUnit.model_construct(
        path="cfg.json", language=None, unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text='{"a": 1}'),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text='{"b": 2}'),
        original_worktree_text='<<<<<<<\n{"a": 1}\n=======\n{"b": 2}\n>>>>>>>\n',
        marker_span=(0, 4), enclosing_symbol=None,
        structural_metadata={}, session_id="s", step_index=0,
        unit_id="u2", conflict_type="AA",
    )
    b3 = ResolveContextBuilder().build(aa)
    assert isinstance(b3.primary_text, str)
    # the model invariant that makes production units safe (frozen)
    import pytest as _pytest
    from pydantic import ValidationError
    with _pytest.raises(ValidationError):
        ConflictSide(label="BASE", text=None)


def test_the_bundle_declares_no_field_nothing_reads():
    """Two ContextBundle fields were computed on every build for a reader
    that did not exist — ``side_summaries`` re-derived the three side
    texts the builder had just read, and ``masked_primary`` was assigned
    the same object as ``primary`` on both paths of the mask guard, so it
    could never differ from it. Both stopped being computed; a field
    that stays declared invites its next writer, so both leave the
    model."""
    from capybase.conflict_model import ContextBundle
    assert "side_summaries" not in ContextBundle.model_fields
    assert "masked_primary" not in ContextBundle.model_fields
