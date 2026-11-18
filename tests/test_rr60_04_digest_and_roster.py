"""RR60-04 — the containment seam's own instrumentation carried the
disease it was built to cure, plus the eight-seat companion roster.

THE PRIMARY: mechanism_attempt's `sides_digest` strict-encoded the
unit's three side texts — RR57-29 surrogateescape carriers for any
unit whose text carries non-UTF-8 bytes (a whole_file unit's sides
are the ENTIRE file) — and `_cascade_mechanism` computes its
state_key at the function's top level, BEFORE the containment try
whose `except` covers only `result = fn(unit)`. The S28-86
docstring's own contract: "an exception in the others propagated
through the un-guarded Phase-1 unit loop and killed the whole
CASE" — the seam's own M10-2 bracket reintroduced exactly that, on
the carrier class. Cured by the R66-IC1 injective-on-text hash law
(surrogatepass — journal.store_gate_buffer's own precedent).

THE ROSTER (eight companion seats, three idioms): the jury anchor
hash (UNGUARDED at the per-claim packet build, before the jurors'
try — surrogatepass), the test-gated probe write and the lineage
digest PAIR and block_insertion's union hashes (surrogateescape —
byte-roundtrip, the pair sharing one idiom for digest
comparability), the review-bundle write (surrogateescape — the
human-review deliverable), and the series-lineage store
(ensure_ascii — the JSON escape round-trips through the store's
own tolerant loader).

Pins: the unguarded pair through their REAL producers (the report's
own parent-RED pair), plus the store roundtrip.
"""
from pathlib import Path
from types import SimpleNamespace as NS

from capybase.jury_evidence import _extract_code_blocks
from capybase.orchestrator import Orchestrator
from capybase.series_lineage import (
    EntityRegion, SeriesLineage, SeriesLineageStore)

SIDES = dict(
    base=NS(text='char *b = "caf\udcff";\n'),
    current=NS(text='char *c = "na\udcffe";\n'),
    replayed=NS(text='char *r = "d\udcffj";\n'),
)


def test_rr60_04_the_cascade_observes_carrier_sides():
    """THE PRIMARY (the report's pin, through the REAL cascade): a
    whole_file-shaped unit whose three sides carry lone surrogates —
    the parent's strict digest raised UnicodeEncodeError at the
    state-key bracket BEFORE the containment try (the docstring's
    own SETUP_FAILED signature: the whole case died); the fix's
    bracket OBSERVES — the state key computes (injective, so the
    same sides key identically), the mechanism runs, declines, and
    the case survives."""
    o = Orchestrator.__new__(Orchestrator)
    o.journal = NS(emit=lambda *a, **k: None)
    o.step = 1
    o.cost_ledger = NS(totals=lambda: {"model_calls": 0})
    o._validation_calls = 0
    o._step_residual_count = lambda: 0
    o._unit_obligation_count = lambda u: 0
    o._v1_shadow = lambda *a, **k: None
    o._routing_shadow = lambda *a, **k: None
    unit = NS(path="w.c", unit_id="w.c:1:0", language="c", **SIDES)
    key1 = o._routing_state_key(unit)
    assert key1 and key1 == o._routing_state_key(unit)  # stable
    seen = []

    def fn(u):
        seen.append(u.unit_id)
    assert o._cascade_mechanism("test_mech", fn, unit) is None
    assert seen == ["w.c:1:0"]               # the mechanism RAN


def test_rr60_04_the_jury_anchor_hash_carries_the_frozen_buffer():
    """THE ROSTER'S UNGUARDED SECOND MEMBER: the evidence packet's
    anchor hash over the frozen buffer's code window — a carrier in
    the window raised UnicodeEncodeError at the per-claim packet
    build (before the jurors' try); the injective hash computes and
    the blocks carry stable identities."""
    frozen = (
        'char *hdr = "caf\udcff";\n'
        "int kept(void) {\n"
        '    char *s = "na\udcffe";\n'
        "    return 1;\n"
        "}\n")
    blocks = _extract_code_blocks(frozen, "function:kept", "c")
    assert blocks, "the anchored window extracts"
    _label, text, h = blocks[0]
    assert "na\udcffe" in text                 # the carrier rode along
    assert h and h == _extract_code_blocks(
        frozen, "function:kept", "c")[0][2]    # stable identity


def test_rr60_04_the_series_lineage_store_roundtrips_carriers(tmp_path):
    """THE ROSTER'S THIRD IDIOM: a lineage whose evidence carries a
    carrier — the append lands (the parent's ensure_ascii=False
    raised at the strict-encoding handle; the entry silently never
    landed for the carrier class) and the store's own tolerant
    loader round-trips the escaped form back to the carrier."""
    store = SeriesLineageStore(tmp_path / "lineage.jsonl")
    carrier_evidence = 'planner region sha256:abc\ncarrier "caf\udcff" kept\n'
    lin = SeriesLineage(
        series_id="s",
        original=EntityRegion(entity="", path="w.c", span=(1, 1)),
        current=EntityRegion(entity="", path="w.c", span=(1, 2)),
        evidence=(carrier_evidence,))
    store.append(lin)
    loaded = store.load()
    assert len(loaded) == 1
    assert any("caf\udcff" in e for e in loaded[0].evidence)
