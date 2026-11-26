"""M12-5: THE SIMILARITY-PROXY INSPECTION (sqlite-0103 and its
siblings) — the verdict pinned as laws, from the case files and the
runner's own metrics. Neither metric is a proxy alone; each is blind
along a different file class:

- ORACLE-SIMILARITY (the set token-jaccard) reads ~0 for a buffer
  that is not the file at all (sqlite-0103's s29 specimen: accepted
  by per-file compile + marker-free, presence 0.0002 — ~1 of 4291
  oracle lines shared, so the buffer shared nothing with even the
  unchanged scaffold). The proxy was RIGHT; the ACCEPTANCE was the
  hole.
- LINE-PRESENCE is meaningless on reflowing generated files (the
  duckdb grammar five: PASS at token 1.0 with presence 0.016-0.39 —
  the sides THEMSELVES sit at that presence in the oracle; any
  resolution, including a correct one, scores there).
- Token-jaccard is structure-blind by construction (set semantics):
  a line scramble of the oracle scores 1.0.

Today sqlite-0103 PASSES at 0.976 under the promoted posture (the
m12-5 re-run, live-verified). M12-4's offline evaluation uses the
metric PAIR, never either alone; oracle similarity never approaches
runtime (standing law).

sqlite-history-0103 left the corpus on 2026-11-26, a case that cannot
pass on this machine. The tests that read it read a synthetic file of its
shape instead (tests/synthetic_cases.py); the numbers the real case gave
are quoted where they were the evidence."""

from __future__ import annotations

import importlib.util
import json
import random
import sys
from pathlib import Path

from tests.synthetic_cases import ordinary_rename_merge

_ROOT = Path(__file__).resolve().parent.parent
_TESTDATA = _ROOT / "extracted-testdata" / "realworld"


def _load_runner():
    spec = importlib.util.spec_from_file_location(
        "live_eval_realworld_proxy",
        _ROOT / "scripts" / "live_eval_realworld.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["live_eval_realworld_proxy"] = mod
    spec.loader.exec_module(mod)  # type: ignore[arg-type]
    return mod


_R = _load_runner()


def _case(cid: str) -> dict:
    return json.loads((_TESTDATA / f"{cid}.json").read_text())


def test_an_ordinary_merge_oracle_is_close_to_both_sides():
    """The inspection's subject had this shape (sqlite-history-0103, a case
    that left the corpus on 2026-11-26 as one that cannot pass here): an
    oracle that is a normal merge of 8 rename-vs-addition regions — one
    side renamed three calls in each (separator/newline -> colSeparator/
    rowSeparator on the real case), the other kept the names and added
    handling, the human combined them. Any correct resolution of such a
    merge lands ~0.95+ against both sides: there is nothing
    'alternative' about the oracle."""
    d = ordinary_rename_merge()
    o = d["expected_resolved"]
    assert _R._token_jaccard(o, d["current"]) > 0.97
    assert _R._token_jaccard(o, d["replayed"]) > 0.95
    assert d["marker_original"].count("<<<<<<<") == 8  # the 8 tiny regions


def test_an_alien_buffer_reads_zero_not_alternative():
    """The s29 specimen's shape: a buffer that is not the file at all
    (on the real case: presence 0.0002 — one of 4291 oracle lines) reads
    token ~0 and presence ~0. A genuinely alternative IMPLEMENTATION of an
    ordinary-merge oracle cannot exist (the test above) — so ~0 on this
    file class means 'not the file', never 'differently correct'."""
    d = ordinary_rename_merge()
    o = d["expected_resolved"]
    alien = "int main(void) { return 0; }\n"
    assert _R._token_jaccard(alien, o) < 0.01
    pres = _R._oracle_line_presence(alien, o)
    assert pres is not None and pres < 0.01


def test_line_presence_is_meaningless_on_reflowing_generated_files():
    """The duckdb grammar five (0057/0061/0062/0097/0101, PASS at
    token 1.0 with presence 0.016-0.39): the SIDES THEMSELVES sit at
    that line-presence in the oracle while sharing the token
    vocabulary wholesale — the file is generated, any regeneration
    reflows every ~92-char line. On this file class line-presence
    scores a CORRECT resolution at ~0.0; token jaccard is the stable
    signal. Pinned on 0097 (the extreme: presence 0.0159, token
    1.0)."""
    d = _case("duckdb-history-0097")
    o = d["expected_resolved"]
    assert _R._token_jaccard(o, d["replayed"]) == 1.0
    pres = _R._oracle_line_presence(d["replayed"], o)
    assert pres is not None and pres < 0.05


def test_token_jaccard_is_structure_blind_by_construction():
    """The mechanism of the blindness: set semantics over whitespace
    tokens. A line scramble of the oracle keeps the token set exactly
    (1.0) while the order score collapses — the metric cannot see
    structure at all, which is why M12-4's evaluation reads the
    PAIR (and why a structural sanity floor, not similarity, is the
    SA candidate for the accepted-alien-buffer hole)."""
    d = ordinary_rename_merge()
    o = d["expected_resolved"]
    lines = o.splitlines()
    rng = random.Random(103)
    rng.shuffle(lines)
    scrambled = "\n".join(lines)
    assert _R._token_jaccard(scrambled, o) == 1.0
    order = _R._oracle_order_score(scrambled, o)
    assert order is not None and order < 0.05


def test_emptiness_looks_like_deletion_respect():
    """The S30-37b reconstruction, pinned: side_preservation counts
    a side's DELETED base lines as preserved when ABSENT from the
    output — an empty buffer automatically preserves every deletion.
    On the real sqlite-history-0103 an empty output scored 0.297/0.106,
    reproducing the s29 alien-buffer row (0.294/0.115); the synthetic
    file of its shape scores 0.287/0.094 (each side adds more than it
    deletes, so emptiness keeps a share of its changes and not all);
    on php-history-0148 (deletion-heavy winner churn) it scores
    0.909/0.500 — BOTH at or above the WORKING floor: EMPTINESS READS
    AS A NEAR-PERFECT MERGE to the WORKING judge. The judge is
    line-SET-membership over the changed lines only — blind to the
    unchanged ~99% of the file (the scaffold), to order, and to
    multiplicity. The eval verdict chain needs the scaffold floor
    (M12-5b)."""
    from capybase.merge_intent import side_preservation
    d = ordinary_rename_merge()
    wp = side_preservation(d["base"], d["current"], "")
    lp = side_preservation(d["base"], d["replayed"], "")
    assert 0.25 < wp < 0.35 and 0.05 < lp < 0.15
    d2 = _case("php-history-0148")
    wp2 = side_preservation(d2["base"], d2["current"], "")
    lp2 = side_preservation(d2["base"], d2["replayed"], "")
    assert wp2 >= 0.5 and lp2 >= 0.5
