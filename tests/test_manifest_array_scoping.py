"""The manifest codec's idempotency gate is table-scoped like its edit.

The engine runs the presence check first, so the gate and try_edit
MUST read the same occurrence of a repeated ``key = [...]`` array:
the gate scoped to the table the ADDITION targets (the context
occurrence whose values carry the added items names that table),
while the array leg of the gate read the FIRST matching table in the
candidate wherever it stood. With the same key in two tables, a
second table's pending addition was certified "already present"
behind the first table's values and never made. The pins hold the
two-table shape: the addition lands in the SECOND table; a
single-table control stays idempotent.
"""

from __future__ import annotations

from capybase.change_accounting import BranchObligation
from capybase.import_union import (
    STATUS_APPLIED,
    STATUS_NOT_APPLICABLE,
)
from capybase.manifest_union import propose_manifest_union


def _ob(line: str) -> BranchObligation:
    return BranchObligation(
        line=line, channel="executable", status="MISSING",
        side="replayed", operation="added", exclusive=False,
    )


_CAND = '[a]\nkey = ["x", "y"]\n\n[b]\nkey = ["x"]\n'
_OTHER = '[a]\nkey = ["x"]\n\n[b]\nkey = ["x", "y"]\n'


def test_second_tables_addition_is_not_certified_by_the_first():
    r = propose_manifest_union(
        _CAND, [_ob('key = ["x", "y"]')], other_side_text=_OTHER)
    assert r.status == STATUS_APPLIED
    # the addition lands in [b]; [a] is untouched
    assert r.text.count('key = ["x", "y"]') == 2


def test_single_table_shape_stays_idempotent():
    resolved = '[a]\nkey = ["x", "y"]\n'
    r = propose_manifest_union(resolved, [_ob('key = ["x", "y"]')])
    assert r.status == STATUS_NOT_APPLICABLE
    assert r.text == resolved
