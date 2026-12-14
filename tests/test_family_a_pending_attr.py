"""A pending attribute row must not leak past the statement it preceded.

Family A records the row of a ``#[...]`` attribute line so the following
braced declaration's span can start at the attribute. The row was cleared
only when a braced declaration was classified — every other statement
boundary (``;``, ``}``, a conflict marker, an import) advanced the
statement trackers without clearing it, so an attribute followed by a
NON-brace statement (the common Rust prefix ``#[cfg(...)]`` + ``use ...;``)
was inherited by the next unrelated braced declaration, whose span then
covered rows it never owned. A ``#!`` shebang line also set the row without
being consumed, so the first declaration's body carried the shebang text.

The same law covers every other ``#`` line the parser consumes as a
complete statement (a stray ``#!`` inner attribute, merge residue): the
row must die there too. And a one-line attribute must only consume its
line when nothing but a comment follows the closing ``]`` — a declaration
after it on the same row is a legal shape the scanner must still see.
"""

import capybase.adapters.abstract_parser as ap


def test_attribute_before_a_use_statement_does_not_attach_to_the_next_fn():
    src = (
        '#[cfg(feature = "serde")]\n'
        "use serde::Serialize;\n"
        "\n"
        "pub struct Point {\n"
        "    x: i32,\n"
        "}\n"
    )
    ir = ap.parse_family_a(src, language="rust")
    flat = ap.all_units_flat(ir)
    pt = next((u for u in flat if u.name == "Point"), None)
    assert pt is not None, "Point must be detected"
    assert pt.span[0] == 3, (
        f"Point's span must start at its own row (3), not at the attribute "
        f"that preceded the use statement; got span={pt.span}"
    )
    assert "use serde" not in pt.body, pt.body


def test_attribute_directly_before_a_decl_still_attaches():
    """The attachment path itself must survive the wider clearing: an
    attribute immediately preceding a braced declaration keeps moving the
    unit's span up to the attribute line."""
    src = "#[derive(Debug)]\npub struct Pair {\n    a: i32,\n}\n"
    ir = ap.parse_family_a(src, language="rust")
    flat = ap.all_units_flat(ir)
    pair = next((u for u in flat if u.name == "Pair"), None)
    assert pair is not None and pair.span[0] == 0, pair.span if pair else "missing"
    assert "#[derive(Debug)]" in pair.body


def test_attribute_row_dies_at_a_consumed_hash_statement():
    """A stray ``#`` line consumed as a complete statement is a statement
    boundary like ``;``/``}``/marker/import: a pending attribute row must
    not survive it and attach to the next unrelated braced declaration.

    The shape is the three-line sequence: a one-line attribute, a stray
    ``#`` line (merge residue, an inner attribute), then a struct. In this
    spelling the stale row is visible in the struct's span through the
    statement-start floor the parser applies for go; in the rust spelling
    the same stale row rides the declaration-start walk-back instead, and
    the boundary clearing shows up in the span only here."""
    src = (
        "#[derive(Debug)]\n"
        "# stray residue\n"
        "struct S {\n"
        "    x: i32,\n"
        "}\n"
    )
    ir = ap.parse_family_a(src, language="go")
    flat = ap.all_units_flat(ir)
    s = next((u for u in flat if u.name == "S"), None)
    assert s is not None, "S must be detected"
    assert s.span[0] == 2, (
        f"S's span must start at its own row (2), not at the attribute that "
        f"preceded the consumed ``#`` statement line; got span={s.span}"
    )
    assert "# stray residue" not in s.body, s.body


def test_attribute_row_dies_at_a_consumed_hash_statement_in_rust():
    """The rust spelling of the same three-line sequence: outside go there
    is no statement-start floor, so a declaration whose preceding consumed
    ``#`` line leaves no ``;``/``}``/``{`` separator must not fall back to a
    byte-0 declaration start — the span opens at the declaration and the
    residue line stays out of its body."""
    src = (
        "#[derive(Debug)]\n"
        "# stray residue\n"
        "struct S {\n"
        "    x: i32,\n"
        "}\n"
    )
    ir = ap.parse_family_a(src, language="rust")
    flat = ap.all_units_flat(ir)
    s = next((u for u in flat if u.name == "S"), None)
    assert s is not None, "S must be detected"
    assert s.span[0] == 2, (
        f"S's span must start at its own row (2), not at the attribute and "
        f"residue that preceded the consumed ``#`` statement line; got "
        f"span={s.span}"
    )
    assert "# stray residue" not in s.body, s.body
    assert "#[derive(Debug)]" not in s.body, s.body


def test_single_line_attribute_does_not_consume_the_decl_after_it():
    """A one-line attribute whose line holds a declaration after the closing
    ``]`` must not swallow that declaration: only a comment may follow."""
    src = "#[derive(Debug)] pub struct Point { x: i32 }\n"
    ir = ap.parse_family_a(src, language="rust")
    flat = ap.all_units_flat(ir)
    pt = next((u for u in flat if u.name == "Point"), None)
    assert pt is not None, (
        f"a struct after a same-line attribute must still be scanned; got "
        f"{[(u.kind, u.name) for u in flat]}"
    )
    assert pt.span[0] == 0, pt.span
    assert "pub struct Point" in pt.body, pt.body


def test_attribute_with_only_a_comment_after_it_still_consumes_the_line():
    """The consume path survives for its real case: an attribute whose tail
    after the closing ``]`` holds nothing but a line comment is consumed
    whole, and it still attaches to the declaration on the next row."""
    src = (
        "#[derive(Debug)] // derived\n"
        "pub struct Point {\n"
        "    x: i32,\n"
        "}\n"
    )
    ir = ap.parse_family_a(src, language="rust")
    flat = ap.all_units_flat(ir)
    pt = next((u for u in flat if u.name == "Point"), None)
    assert pt is not None, "Point must be detected"
    assert pt.span[0] == 0, (
        f"the attribute (with its trailing comment) still precedes Point; "
        f"span must start at row 0; got span={pt.span}"
    )
    assert "#[derive(Debug)]" in pt.body, pt.body
    assert "pub struct Point" in pt.body, pt.body


def test_shebang_is_consumed_as_its_own_statement():
    """A ``#!`` line must take the consume-line path: its text never joins
    the token buffer, so the statement after it classifies cleanly."""
    src = (
        "#!/usr/bin/env node\n"
        "const limit = 5;\n"
        "function main() {\n"
        "    return limit;\n"
        "}\n"
    )
    ir = ap.parse_family_a(src, language="javascript")
    flat = ap.all_units_flat(ir)
    assert any(
        u.kind == ap.KIND_FIELD and u.name == "limit" for u in flat
    ), (
        f"the statement after a shebang must classify (the shebang line was "
        f"not consumed and polluted the token buffer): got "
        f"{[(u.kind, u.name) for u in flat]}"
    )
    assert any(u.name == "main" for u in flat)
