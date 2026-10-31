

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


def test_rr16_35_record_is_idempotent_on_the_finalized_instance():
    """RR16-35: record() finalizes the caller's instance IN PLACE,
    so the second record of the same object arrived stamped and the
    generated-fields gate raised — the class's own promise ("re-
    recording the same content is idempotent") crashed the retry
    loop. Three laws: (1) an id the store knows returns the stored
    record; (2) the untraced refusal runs BEFORE finalize (a
    rejected record used to leave the instance stamped, permanently
    poisoning a corrected retry); (3) fingerprints hash in RECURSIVE
    canonical order — repr(sorted(items())) sorted outer keys only,
    so a nested path_heads dict addressed the same content
    differently by insertion order."""
    import pytest
    from capybase.series_counterexample import (
        CounterexampleFabric, SeriesCounterexample,
    )

    def mk(path_heads):
        return SeriesCounterexample(
            originating_commit="abc123", failure_family="compile",
            witness="w.rs:12", implicated_regions=["r1"],
            implicated_symbols=["s1"],
            dependency_path=[("later", "earlier", "ev")],
            fingerprints={"origin_tree": "t1",
                          "path_heads": path_heads})

    fab = CounterexampleFabric()
    ce = mk({"b.py": "h2", "a.py": "h1"})
    first = fab.record(ce)
    # the idempotency promise: the SAME instance records twice
    # (pre-fix: ValueError "GENERATED — supply the content only")
    second = fab.record(ce)
    assert first is second

    # content-addressing survives nested insertion order (pre-fix:
    # two ids for one content, the fabric recorded both)
    a = fab.record(mk({"a.py": "h1", "b.py": "h2"}))
    b = fab.record(mk({"b.py": "h2", "a.py": "h1"}))
    assert a is b
    assert len(fab._all) == 1

    # the untraced refusal leaves the instance UNSTAMPED and the
    # corrected retry legal (pre-fix: stamped, retry raised forever)
    bad = SeriesCounterexample(
        originating_commit="a", failure_family="f", witness="w",
        implicated_regions=[], implicated_symbols=[],
        dependency_path=[], fingerprints={})
    with pytest.raises(ValueError, match="untraced"):
        fab.record(bad)
    assert not bad.counterexample_id and not bad.statement
    bad.dependency_path = [("later", "earlier", "ev")]
    assert fab.record(bad).counterexample_id

    # the spoof rail still stands: an UNKNOWN caller-set id refuses
    spoof = SeriesCounterexample(
        originating_commit="a", failure_family="f", witness="w",
        implicated_regions=["r"], implicated_symbols=["s"],
        dependency_path=[("l", "e", "x")], fingerprints={},
        counterexample_id="deadbeef0000ffff")
    with pytest.raises(ValueError, match="GENERATED"):
        fab.record(spoof)
