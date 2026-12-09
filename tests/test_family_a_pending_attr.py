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
