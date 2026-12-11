"""The duplicate-definition note's pass 2 must cite the outside copy.

Pass 2 checked that a candidate-defined name exists outside the region
and then grepped the FULL marker-laden original — first match, no remap.
When the in-region copy (the one the candidate is replacing) comes
first in the file, the note named it ("defined at line 2") while the
true definition lives after the region — the seat pass 1's rest-of-
region guard (RR29-62) already fixed. Synthetic text; no real project's
content.
"""

from __future__ import annotations

import re
from types import SimpleNamespace as NS

from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.dup_definition_evidence import (
    _enrich_duplicate_definition_failures,
)

_ORIG = (
    "<<<<<<<\n"
    "void collector(void) {\n"
    "    return 0;\n"
    "}\n"
    "=======\n"
    ">>>>>>>\n"
    "\n"
    "void keeper(void) {\n"
    "    return 1;\n"
    "}\n"
    "\n"
    "void collector(void) {\n"
    "    return 2;\n"
    "}\n"
)


def test_note_pass2_cites_the_outside_definition():
    unit = ConflictUnit(
        session_id="s", step_index=1, path="m.c", language="c",
        unit_id="m.c:1:0", marker_span=(0, 5),
        base=ConflictSide(label="BASE", text="x\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="x\n"),
        original_worktree_text=_ORIG)
    # the candidate authors its own copy; the failure names no ::Class
    # form, so pass 1 does not fire and the note rides on pass 2
    cand = NS(resolved_text="void collector(void) {\n    return 3;\n}\n")
    fail = NS(
        message="m.c:12:5: error: redefinition of 'collector'")
    _enrich_duplicate_definition_failures(
        unit, cand, NS(passed=False, hard_failures=[fail]))
    m = re.search(r"collector \(defined at line (\d+)\)", fail.message)
    assert m is not None, fail.message
    # line 12 is the outside copy; the in-region copy sits at line 2
    assert int(m.group(1)) == 12, m.group(1)
