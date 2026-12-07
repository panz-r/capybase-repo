"""RR61-06 + REV-REPORT-51 §3.05 — the store-class family's memory
tier and the validator's frozen window, cured (the RR60-04 roster
one tier and one seat wider).

RR61-06: four store-tier seats wrote carriers strictly — the two
JSONL corpus writers (memory/store.py's resolution-memory append —
SILENTLY lost inside the orchestrator's best-effort guard; the
experience flywheel's append, journaled) and the content-key PAIR
(vector_index.content_key / retriever._example_key_str — a carrier
key made the sqlite bind raise and ONE carrier example poisoned
the ENTIRE add() batch: every clean example in the call also never
landed, the durable vector cache permanently cold for any corpus
containing a single carrier). Cure: ensure_ascii=True ×4, the pair
TOGETHER (the docstring's round-trip law).

§3.05 (the adjacent code seat): jury_evidence's frozen-window hash
strict-encoded the same carrier buffer the cured block-hash seat
one function over narrates as handled — the validator runs
UNGUARDED from the per-claim packet build. Cure: surrogatepass
(the R66-IC1 injective law).

Pins run the REAL producers: ExperienceStore, the resolution
memory store, the REAL SqliteVecCache batch, the REAL
build_evidence_packet → validate_evidence_packet chain.
"""
from types import SimpleNamespace as NS

from capybase.experience import RepairExperience
from capybase.jury_evidence import (
    build_evidence_packet, validate_evidence_packet)
from capybase.memory.vector_index import SqliteVecCache, content_key

BASE = 'char *b = "caf\udce9";\n'
CUR = 'char *c = "na\udcffe";\n'
REP = 'char *r = "d\udcffj";\n'
RES = 'int merged(void);\n'


def test_rr61_06_experience_store_roundtrips_carriers(tmp_path):
    """THE REPORT'S PIN: a carrier RepairExperience through the REAL
    append + load — the record lands and the carrier texts restore
    byte-exact (parent-RED: the UnicodeEncodeError at the strict
    handle inside the fail-open guard — the P74 miner's record
    silently never landed for carrier plans)."""
    from capybase.experience import ExperienceStore
    es = ExperienceStore(tmp_path / "exp.jsonl")
    from capybase.experience import PROVENANCE_DETERMINISTIC_PROVEN
    rec = RepairExperience(
        provenance=PROVENANCE_DETERMINISTIC_PROVEN,
        problem_keys=("D0:w.c:x",), problem_evidence=(),
        plan_id="p", plan_origin="deterministic",
        mechanisms=("typed_REPLACE_REGION",), files=("w.c",),
        rewrites=((BASE, CUR),), rounds=1)
    es.append(rec)
    loaded = es.load()
    assert len(loaded) == 1
    assert loaded[0].rewrites == ((BASE, CUR),)


def test_rr61_06_memory_store_roundtrips_carriers(tmp_path):
    """The SILENT-loss seat: a carrier record through the REAL
    resolution-memory append + the load barrier — the record lands
    (parent-RED: the strict handle raised inside the orchestrator's
    bare best-effort guard, no journal emit — the RAG few-shot
    corpus never saw the carrier class)."""
    from capybase.conflict_model import HistoricalExample
    from capybase.memory.store import Experience, ExperienceStore
    ms = ExperienceStore(tmp_path / "mem.jsonl")
    ms.append(Experience(
        example=HistoricalExample(
            base=BASE, current=CUR, replayed=REP, resolved=RES,
            summary="carrier roundtrip"),
        outcome="accepted"))
    loaded = list(ms)
    assert len(loaded) == 1
    assert loaded[0].example.base == BASE
    assert loaded[0].example.resolved == RES


def test_rr61_06_the_cache_key_is_derived_once_and_stays_ascii():
    """The vector cache's key was derived twice — content_key here, and
    a private copy in the retriever for its cache path — with each
    docstring saying the two MUST change together. A copy that drifted
    would have been a cold cache on every run, silently. One derivation
    now: the retriever imports it beside the cache builder, and derives
    none of its own. The string is pure ASCII — the sqlite bind can never
    see a carrier (parent-RED: ensure_ascii=False left the lone surrogate
    raw in the key)."""
    import inspect

    from capybase.memory import retriever

    src = inspect.getsource(retriever)
    assert "_example_key_str" not in src
    assert "build_cached_vectors, content_key" in src
    k1 = content_key(BASE, CUR, REP, RES, model="m")
    assert k1.isascii()


def test_rr61_06_a_mixed_batch_persists_wholesale(tmp_path):
    """THE BATCH-POISONING PIN: one carrier + several clean examples
    in ONE add() call through the REAL SqliteVecCache — every row
    persists, carrier included (parent-RED: the bind raised at the
    FIRST carrier key inside the try/except-pass and the table held
    ZERO rows — the whole batch lost, the cache permanently cold)."""
    cache = SqliteVecCache(tmp_path / "vecs")
    vecs = [[0.1, 0.2, 0.3], [0.4, 0.5, 0.6], [0.7, 0.8, 0.9]]
    keys = [content_key(f"clean{i}", CUR, REP, RES, model="m")
            for i in range(2)] + [
        content_key(BASE, CUR, REP, RES, model="m")]   # the carrier
    cache.add(vecs, keys)
    # load() returns the WHOLE table (vectors, keys) — assert every
    # batch key persisted, the carrier's included
    _vecs_out, keys_out = cache.load()
    assert sorted(keys_out) == sorted(keys), (
        "the whole batch persisted — no carrier poisoning")


def test_rr51_05_the_validator_hashes_the_carrier_window():
    """§3.05's PIN: a carrier-bearing frozen buffer through the REAL
    build_evidence_packet → validate_evidence_packet chain — the
    packet validates (parent-RED: the frozen-window hash's bare
    .encode() raised UnicodeEncodeError at the unguarded per-claim
    build, one function over the comment narrating the cure)."""
    frozen = (
        'char *hdr = "caf\udce9";\n'
        "int kept(void) {\n"
        '    char *s = "na\udcffe";\n'
        "    return 1;\n"
        "}\n")
    claim = NS(
        id="c0", text="the helper returns one", origin="inherited_exact",
        anchor_symbol="function:kept", variants=())
    packet = build_evidence_packet(
        claim, frozen, [], unit_id="u", lang="c")
    errors = validate_evidence_packet(packet, frozen, [])
    # every code evidence's anchor hash belongs to the frozen buffer
    assert all("anchor" not in e for e in errors), errors
