"""M13-2 (S30-53): THE PERSISTENT CROSS-COMMIT LINEAGE — seed only,
with the registration's pinned laws: REUSE (the persistent lookup),
INVALIDATION (tree changes stale the proof; recompute — a stale entry
never itself increases mapping authority), STALE-REFUSED (the second
guard: a passing transport-eligibility gate alone can NEVER make
stale — or coincidentally-matching — lineage safe), the changed
region never re-proves, the ORIGIN ADVANCES with history (S30-53b),
the audit field cannot smuggle authority (S30-53b), and no proof
without a tree anchor (S30-53b)."""

from __future__ import annotations

from capybase.series_plan import (
    AUTHORITATIVE,
    CANDIDATE_ONLY,
    STALE,
    LineageStore,
)


def _finder_factory(trees):
    """file+entity -> (span, fingerprint) in the GIVEN tree text."""
    def finder(file, entity):
        text = trees.get(file, "")
        i = text.find(f"def {entity}(")
        if i < 0:
            return None
        nxt = text.find("\ndef ", i + 4)
        body = text[i:nxt if nxt > 0 else len(text)]
        import hashlib
        return (i, i + len(body)), hashlib.sha256(
            body.encode()).hexdigest()[:16]
    return finder


T1 = {"a.py": "def foo():\n    return 1\n"}
T1_MOVED = {"a.py": "x = 0\n\ndef foo():\n    return 1\n"}
T2 = {"a.py": "x = 0\n\ndef foo():\n    return 2\n"}


def _seed():
    store = LineageStore()
    ent = store.record("a.py", "foo", "sha-C1", _finder_factory(T1)(
        "a.py", "foo")[1])
    return store, ent


def test_reuse_and_the_proof():
    store, ent = _seed()
    assert store.get("a.py", "foo") is ent          # the persistent entry
    assert store.authority(ent, "oid1") in (CANDIDATE_ONLY, STALE)
    assert store.prove(ent, "oid1", _finder_factory(T1)) is True
    assert store.authority(ent, "oid1") == AUTHORITATIVE
    assert store.get("a.py", "foo") is ent           # same entry reused


def test_invalidation_on_tree_change():
    store, ent = _seed()
    assert store.prove(ent, "oid1", _finder_factory(T1)) is True
    # the tree moves (the region shifted): the proof is STALE — the
    # entry never carries authority at the new OID by itself
    assert store.authority(ent, "oid2") == STALE
    # recompute: a fresh proof at the new OID restores authority (the
    # same fingerprint — the region identity held through the move)
    assert store.prove(ent, "oid2", _finder_factory(T1_MOVED)) is True
    assert store.authority(ent, "oid2") == AUTHORITATIVE
    assert store.authority(ent, "oid1") == STALE      # the old is gone


def test_stale_refused_even_with_eligibility():
    """THE SECOND GUARD: a passing transport-eligibility gate alone
    can NEVER make stale lineage safe."""
    store, ent = _seed()
    assert store.prove(ent, "oid1", _finder_factory(T1)) is True
    # stale + eligible -> REFUSED
    assert store.safe_to_apply(ent, "oid2", eligibility=True) is False
    # proven-fresh + eligible -> allowed
    assert store.safe_to_apply(ent, "oid1", eligibility=True) is True
    # proven-fresh + failing eligibility -> refused (the chain needs
    # BOTH)
    assert store.safe_to_apply(ent, "oid1", eligibility=False) is False
    assert store.safe_to_apply(ent, "oid1", eligibility=None) is False


def test_the_changed_region_never_re_proves():
    """The content changed (a different fingerprint at the new tree):
    the proof FAILS — a coincidentally-matching NAME is not region
    identity; the entry drops to candidate, never authoritative."""
    store, ent = _seed()
    assert store.prove(ent, "oid1", _finder_factory(T1)) is True
    assert store.prove(ent, "oid2", _finder_factory(T2)) is False
    assert store.authority(ent, "oid2") == CANDIDATE_ONLY
    assert store.safe_to_apply(ent, "oid2", eligibility=True) is False


def test_the_origin_advances_with_history():
    """The replay pattern (S30-53b): a later topic commit (C4) touches
    the region — the origin MOVES with it and the live proof is void
    (it described C1's region content). Re-proving against C4's
    fingerprint restores authority; the entry is the SAME object
    (persistence without silent origin drop)."""
    store, ent = _seed()
    assert store.prove(ent, "oid1", _finder_factory(T1)) is True
    fp_c4 = _finder_factory(T2)("a.py", "foo")[1]
    same = store.record("a.py", "foo", "sha-C4", fp_c4)
    assert same is ent                        # the persistent entry
    assert same.origin_sha == "sha-C4"        # the origin advanced
    assert same.origin_fingerprint == fp_c4
    assert store.authority(ent, "oid1") == CANDIDATE_ONLY  # voided
    assert store.prove(ent, "oid2", _finder_factory(T2)) is True
    assert store.authority(ent, "oid2") == AUTHORITATIVE
    assert store.safe_to_apply(ent, "oid2", eligibility=True) is True


def test_the_field_cannot_smuggle_authority():
    """transport_eligible is an AUDIT RECORD only (S30-53b): a
    recorded True never substitutes for the live eligibility
    parameter in the second guard."""
    store, ent = _seed()
    assert store.prove(ent, "oid1", _finder_factory(T1)) is True
    ent.transport_eligible = True
    assert store.safe_to_apply(ent, "oid1", eligibility=False) is False
    assert store.safe_to_apply(ent, "oid1", eligibility=None) is False


def test_no_proof_without_a_tree_anchor():
    """An empty tree_oid is refused outright (S30-53b): it must never
    silently destroy a live proof taken against a real tree."""
    store, ent = _seed()
    assert store.prove(ent, "oid1", _finder_factory(T1)) is True
    assert store.prove(ent, "", _finder_factory(T1_MOVED)) is False
    # the live proof at oid1 SURVIVES the anchorless call untouched
    assert store.authority(ent, "oid1") == AUTHORITATIVE
    assert store.safe_to_apply(ent, "oid1", eligibility=True) is True
