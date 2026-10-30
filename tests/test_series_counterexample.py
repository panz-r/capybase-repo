

def test_rr15_49_permuted_collections_hash_identically():
    """RR15-49: finalize hashed implicated_regions/symbols in ARRIVAL
    order (sets and walkers iterate nondeterministically) while
    fingerprints.items() was sorted one line below for exactly this
    reason — the same semantic failure produced two ids, the fabric
    recorded both, and reconsideration prompts carried the duplicate
    (probe pre-fix: b8fbf923... vs 8eaf6cda... on permuted lists)."""
    from capybase.series_counterexample import (
        CounterexampleFabric, SeriesCounterexample,
    )

    def mk(symbols, regions):
        return SeriesCounterexample(
            originating_commit="abc123", failure_family="compile",
            witness="w.rs:12", implicated_regions=regions,
            implicated_symbols=symbols,
            dependency_path=[("later", "earlier", "ev")],
            fingerprints={})

    a = mk(["handle_event", "process_queue"], ["r1", "r2"]).finalize()
    b = mk(["process_queue", "handle_event"], ["r2", "r1"]).finalize()
    assert a.counterexample_id == b.counterexample_id

    # the fabric dedups: two recordings, one entry
    fab = CounterexampleFabric()
    ra = fab.record(mk(["handle_event", "process_queue"], ["r1", "r2"]))
    rb = fab.record(mk(["process_queue", "handle_event"], ["r2", "r1"]))
    assert ra.counterexample_id == rb.counterexample_id
    assert len(fab._all) == 1

    # control: genuinely different content keeps a distinct id
    assert mk(["other"], ["r1"]).finalize().counterexample_id \
        != a.counterexample_id
