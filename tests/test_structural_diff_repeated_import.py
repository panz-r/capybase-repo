"""A legal repeated import must not decline the three-way structural diff.

A C header may carry the same ``#include`` twice — legal, include-guarded
source. Both lines parse as ``MODULE_STMT`` units with the same
``(kind, name)`` identity, and the diff's duplicate-identity decline (built
for method overloads / re-definitions, which would silently collide in the
identity-keyed dicts) treated the repetition the same way: the whole file
lost the structural context annotation, the import-surface block and
``required_units``. Module statements are not definition-typed entities —
every other consumer of the unit walk excludes them — so the decline
checks definition-typed units only.
"""

import capybase.adapters.abstract_parser  # noqa: F401 — first: this breaks the
# abstract_parser -> structural_context -> structural_diff import cycle when
# this file is collected standalone.
from capybase.adapters.structural_diff import (
    _CHANGE_KIND_MODIFIED_LEFT,
    compute_structural_diff_3way,
)


def _header(fn_body: str) -> str:
    return (
        "#ifndef UTILS_H\n"
        "#define UTILS_H\n"
        "\n"
        "#include <stdint.h>\n"
        "#include <stdint.h>\n"
        "\n"
        "int " + fn_body + "\n"
        "#endif\n"
    )


def test_repeated_include_does_not_decline_the_diff():
    base = _header("add(int a, int b) {\n    return a + b;\n}")
    left = _header("add(int a, int b) {\n    return a + b + 1;\n}")
    diff = compute_structural_diff_3way(base, left, base, language="c")
    assert diff is not None, (
        "a repeated include-guarded import is legal source; the diff must "
        "not decline the whole file over duplicate module_stmt identities"
    )
    change_by_name = {a.base.name: a.change_kind for a in diff.aligned}
    assert change_by_name.get("add") == _CHANGE_KIND_MODIFIED_LEFT, change_by_name


def test_genuine_duplicate_definitions_still_decline():
    """The exemption is scoped to module statements: a real overload pair
    (two functions of one name) must still decline, so the conflict
    escalates instead of silently collapsing in the identity dicts."""
    base = (
        "def f():\n"
        "    return 1\n"
        "def f(x):\n"
        "    return x\n"
    )
    left = base.replace("return 1", "return 10")
    diff = compute_structural_diff_3way(base, left, base, language="python")
    assert diff is None, "duplicate definition-typed identities must decline"
