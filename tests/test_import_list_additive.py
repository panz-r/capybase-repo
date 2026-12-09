"""The copy-side obligation walk reads shared-item import lists as additive.

Both obligation producers refine an "exclusive" verdict when two
``use path::{a, b}`` lines share an anchor. The genuine-merge walk
treats ANY shared item (or a superset relation) as additive — two
lists growing one base list — because a superset-only test would
still read ``{Foo, Bar}`` against ``{Foo, Baz}`` as exclusive. The
walk taken when the candidate copies one side verbatim carried only
that superset-only test, so the same overlapping-list shape stayed
"exclusive" there: nothing was reported missing, and the dropped
items shipped behind a clean certificate. The pins hold the
overlapping shape at the copy-side walk (red on the superset-only
test) and the genuinely disjoint control (still exclusive).
"""

from __future__ import annotations

from capybase.change_accounting import derive_missing_obligations

_BASE = "fn a() {}\n"
_CURRENT = "use util::{MapErrLayer, Oneshot};\nfn a() {}\n"
_REPLAYED = "use util::{MapErrLayer, BoxCloneService};\nfn a() {}\n"


def test_overlapping_import_lists_report_the_dropped_items():
    """Candidate copies current verbatim; replayed's list shares
    MapErrLayer but adds BoxCloneService — additive, not a choice."""
    obs = derive_missing_obligations(_BASE, _CURRENT, _REPLAYED, _CURRENT)
    assert len(obs) == 1
    assert obs[0].line.strip() == \
        "use util::{MapErrLayer, BoxCloneService};"
    assert obs[0].exclusive is False


def test_genuinely_disjoint_lists_stay_exclusive():
    current = "use util::{Gamma};\nfn a() {}\n"
    replayed = "use util::{Alpha, Beta};\nfn a() {}\n"
    obs = derive_missing_obligations(_BASE, current, replayed, current)
    assert len(obs) == 1
    assert obs[0].exclusive is True
