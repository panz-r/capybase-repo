"""An indented conflict marker must still be a scope boundary in Family A.

The marker gate admitted leading whitespace (an indented marker is a
boundary — Family B takes the whole line and strips it), but the
classification sliced the seven-character marker head from the LINE START,
so an indented marker's slice carried the indent and read as non-marker.
The marker was never recognized and the ``<``/``=``/``>`` characters
accumulated into the token buffer: the next real declaration's ``;``-
terminated field classification then matched against a junk-prefixed
buffer (the regex is anchored at the start) and the declaration silently
disappeared from the units the model is shown.
"""

import capybase.adapters.abstract_parser as ap


def test_indented_markers_reset_the_token_buffer():
    src = (
        "fn top() {\n"
        "    let a = 1;\n"
        "}\n"
        "    <<<<<<< head\n"
        "    =======\n"
        "    x = other();\n"
        "    >>>>>>> head\n"
        "pub const LIMIT: u32 = 5;\n"
    )
    ir = ap.parse_family_a(src, language="rust")
    flat = ap.all_units_flat(ir)
    fields = [u for u in flat if u.kind == ap.KIND_FIELD]
    assert any(u.name == "LIMIT" for u in fields), (
        f"a declaration after an indented-marker region must survive: got "
        f"{[(u.kind, u.name) for u in flat]}"
    )


def test_unindented_markers_still_work():
    """Control: the pre-existing unindented path keeps detecting the same
    declaration."""
    src = (
        "fn top() {\n"
        "    let a = 1;\n"
        "}\n"
        "<<<<<<< head\n"
        "=======\n"
        ">>>>>>> head\n"
        "pub const LIMIT: u32 = 5;\n"
    )
    ir = ap.parse_family_a(src, language="rust")
    flat = ap.all_units_flat(ir)
    assert any(
        u.kind == ap.KIND_FIELD and u.name == "LIMIT" for u in flat
    ), [(u.kind, u.name) for u in flat]
