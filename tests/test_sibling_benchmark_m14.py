"""M14-6 (S30-94): THE FROZEN SIBLING BENCHMARK — the four-way
harvest over the corpus's merges (per case: the topic's repeated
sites correlated against the evolved target and the AUTHORITATIVE
human resolution), the census with every outcome counted, and the
content-addressed, sha-stamped manifest."""

from __future__ import annotations

from types import SimpleNamespace

from capybase.sibling_benchmark import (
    harvest_case,
    harvest_corpus,
)
from capybase.sibling_evidence import CORRELATED


def _case(cid="c-001"):
    """A case whose topic edit performs an identical 3-recurrence
    transformation; the evolved target matches one site's lines
    exactly, and the human resolution carries the adapted
    realization."""
    return SimpleNamespace(
        id=cid, path="m.py",
        base=("def a():\n    guard()\n    return 1\n\n"
              "def b():\n    guard()\n    return 2\n\n"
              "def c():\n    guard()\n    return 3\n"),
        replayed=("def a():\n    guard(strict=True)\n"
                  "    return 1\n\n"
                  "def b():\n    guard(strict=True)\n"
                  "    return 2\n\n"
                  "def c():\n    guard(strict=True)\n"
                  "    return 3\n"),
        # the evolved target's version of the file (T0)
        current=("def a():\n    guard()\n    return 1\n\n"
                 "def b():\n    guard()\n    return 2\n\n"
                 "def c():\n    guard()\n    return 3\n"
                 "# evolved\n"),
        # the HUMAN merge (T1): two clean, one ADAPTED
        expected_resolved=(
            "def a():\n    guard(strict=True)\n    return 1\n\n"
            "def b():\n    guard(strict=True)\n    return 2\n\n"
            "def c():\n    guard(strict=True, mode=EVOLVED)\n"
            "    return 3\n# evolved\n"))


def test_one_case_harvests_rows_with_the_census():
    census, rows = harvest_case(_case())
    assert census.cases_with_sites == 1
    assert census.outcomes.get(CORRELATED) == 3
    assert len(rows) == 3
    # the rows are content-addressed and carry the four-way
    for r in rows:
        assert len(r.row_id) == 16
        assert r.case_id == "c-001"
    # the ADAPTED realization preserved verbatim
    adapted = [r for r in rows if r.t1 != r.s1]
    assert any("mode=EVOLVED" in r.t1 for r in adapted)


def test_a_siteless_case_counts_honestly():
    case = SimpleNamespace(
        id="c-002", path="m.py",
        base="one\ntwo\n", replayed="one\nTWO\n",
        current="one\ntwo\n", expected_resolved="one\nTWO\n")
    census, rows = harvest_case(case)
    assert census.cases_without_sites == 1
    assert rows == []
    # RR25-21 evolution: the abstention is an OUTCOME (the
    # oversized leg always recorded one) — this case's texts
    # differ, so the siteless read is the abstained bucket
    assert census.outcomes == {"abstained": 1}


def test_the_corpus_harvest_stamps_the_manifest():
    out = harvest_corpus([_case("c-001"), _case("c-002-x"),
                          _case("c-003")])
    m = out["manifest"]
    assert m["cases"] == 3
    # the RAW row count (per occurrence) vs the UNIQUE rows: the
    # fixture's first two sites share content WITHIN each case —
    # the dedup collapses them (9 raw, 6 unique, 3 dropped ×3
    # cases = 9 dropped... per case: 3 raw -> 2 unique)
    assert m["rows"] == 9
    assert m["unique_rows"] == 6
    assert m["duplicate_rows_dropped"] == 3
    assert len(out["rows"]) == 6
    assert m["outcomes"].get(CORRELATED) == 9
    assert len(m["rows_sha"]) == 16
    # the stable row order (content-addressed, sorted)
    ids = [r.row_id for r in out["rows"]]
    assert ids == sorted(ids)
    # determinism: the same corpus harvests the same manifest
    out2 = harvest_corpus([_case("c-001"), _case("c-002-x"),
                           _case("c-003")])
    assert out2["manifest"]["rows_sha"] == m["rows_sha"]
    # THE S30-94b DEDUP: identical four-way CONTENT rides ONCE —
    # the row_ids UNIQUE, the duplicates counted in the manifest
    ids = [r.row_id for r in out["rows"]]
    assert len(set(ids)) == len(ids)
    dup_corpus = [_case("c-001"), _case("c-001")]
    out3 = harvest_corpus(dup_corpus)
    ids3 = [r.row_id for r in out3["rows"]]
    assert len(set(ids3)) == len(ids3)
    assert out3["manifest"]["rows"] == 6
    # per case 3 raw -> 2 unique (the same-content sites); the
    # two identical cases share ids -> 2 unique total, 4 dropped
    assert out3["manifest"]["unique_rows"] == 2
    assert out3["manifest"]["duplicate_rows_dropped"] == 4


# --- M14-6's acceptance-gate half (S30-103): the negative
# --- generalization fixtures ---

def test_every_negative_fixture_passes_its_own_gate():
    """The fixtures are SELF-VERIFYING: each hand-authored
    negative passes its per-class gate — the adaptation rows make
    the naive proposal PROVABLY wrong, the coincidental row stays
    at the mechanical floor, the poisoned rows are filtered at
    the ask's door."""
    from capybase.sibling_benchmark import (
        all_negative_fixtures,
        check_negative_fixture,
    )
    fixtures = all_negative_fixtures()
    assert len(fixtures) == 6
    for fix in fixtures:
        ok, why = check_negative_fixture(fix)
        assert ok, (fix.fixture_id, why)
    # the gate BITES (the S30-103b review): a fixture whose
    # site-before MISMATCHES (S0 != T0) breaks the four-way shape
    # — refused, never a silent pass
    from capybase.sibling_benchmark import (
        NEG_ADAPTATION,
        NegativeFixture,
    )
    broken = NegativeFixture(
        fixture_id="neg-broken", negative_class=NEG_ADAPTATION,
        s0="    a()\n", s1="    b()\n",
        t0="    DIFFERENT()\n", t1="    c()\n")
    ok, why = check_negative_fixture(broken)
    assert ok is False and "S0 == T0" in why


def test_the_naive_proposal_is_provably_wrong_on_adaptations():
    """THE GATE'S POINT: the naive baseline (propose the
    sibling-observed S1 verbatim) is WRONG on every adaptation
    row — the deletion negative (proposing the empty VALUE would
    delete a live call), the adaptation negative (missing
    mode=EVOLVED), the reorder negative (the site gained an
    argument instead)."""
    from capybase.sibling_benchmark import (
        NEG_ADAPTATION,
        all_negative_fixtures,
        naive_sibling_proposal,
    )
    adaptations = [f for f in all_negative_fixtures()
                   if f.negative_class == NEG_ADAPTATION]
    assert len(adaptations) == 3
    for fix in adaptations:
        assert naive_sibling_proposal(fix) != fix.t1, fix.fixture_id
    # the sharpest row pinned by id: the deletion
    by_id = {f.fixture_id: f for f in adaptations}
    deletion = by_id["neg-adapt-002"]
    assert deletion.s1 == ""               # the empty VALUE
    assert deletion.t1 == "    log(x, level=DEBUG)\n"


def test_the_mechanical_floor_never_upgrades():
    """The coincidental negative: the trailing-comma brace sweep
    mines at >= 3 repeats (valid EXAMPLE rows) while ONE identity
    keeps the tier at reuse_only — never a generalized schema
    over structural mechanics (the S30-94 quality fact, now a
    gated fixture)."""
    from capybase.sibling_benchmark import (
        NEG_COINCIDENTAL,
        all_negative_fixtures,
    )
    from capybase.sibling_evidence import (
        TIER_REUSE_ONLY,
        mine_repeated_sites,
        support_tier,
    )
    fix = next(f for f in all_negative_fixtures()
               if f.negative_class == NEG_COINCIDENTAL)
    rep = mine_repeated_sites(fix.fixture_id, fix.before,
                              fix.after)
    assert rep.sites and rep.sites[0].repeats >= 3
    assert rep.independent == 1
    assert support_tier(rep.independent) == TIER_REUSE_ONLY


def test_rr19_30_row_id_framing_is_injective_over_pipes():
    """RR19-30 (fails pre-fix; the report's OWN examples were miscomputed —
    its two cited rows hash differently — but the CLASS is real, live-probed):
    the plain pipe join let a pipe inside a field migrate the field boundary,
    s0='a|b',s1='c' vs s0='a',s1='b|c' hashing IDENTICALLY — and Rust closure
    bodies ('iter.map(|x| ...)') carry pipes routinely, so a distinct
    observation could be erased as a harvest 'duplicate'. Length-prefixed
    framing (the RR19-02 house shape). The width stays 16 hex chars (64
    bits; birthday bound ~2^32 rows — the truncation leg declined)."""
    from capybase.sibling_benchmark import BenchmarkRow
    a = BenchmarkRow(case_id="c", path="p", s0="a|b", s1="c",
                     t0="d", t1="e", correspondence=()).finalize()
    b = BenchmarkRow(case_id="c", path="p", s0="a", s1="b|c",
                     t0="d", t1="e", correspondence=()).finalize()
    assert a.row_id != b.row_id, (a.row_id, b.row_id)
    # pipes everywhere in every field still injective vs shifted splits
    c = BenchmarkRow(case_id="c", path="p", s0="a", s1="b",
                     t0="d|e", t1="", correspondence=()).finalize()
    d = BenchmarkRow(case_id="c", path="p", s0="a", s1="b",
                     t0="d", t1="e|", correspondence=()).finalize()
    assert c.row_id != d.row_id
    # identical rows keep one identity (the dedup's purpose, unchanged)
    e = BenchmarkRow(case_id="c", path="p", s0="a|b", s1="c",
                     t0="d", t1="e", correspondence=()).finalize()
    assert e.row_id == a.row_id


def test_rr25_21_limit_intake_outcomes_and_family_gate():
    """RR25-21 (probes verbatim: harvest_corpus([case], limit=0)
    read 'if limit' FALSY and harvested the WHOLE corpus (1 case
    at a zero limit); a generator stream crashed TypeError on the
    slice; and the siteless abstention left outcomes {} so the
    manifest undercounted every no-change/abstained case — the
    oversized leg always recorded {'oversized': 1}). The NEG_
    COINCIDENTAL gate also grew family-blind eyes: a before/after
    forming a generalized CALL family (>= 3 sites, varying
    arguments) passed the repeated-pair tier check while M14-2's
    family miner generalizes exactly that shape — 'never a
    schema' now means never a family either. Leg 2b (t0/t1
    blindness on NEG_POISONED) REJECTED as already-fail-safe: the
    stash check refuses any fixture whose s0/s1 pair is not
    unsealable, so a marker parked in t0/t1 with a clean pair
    reads the gate's refusal, not a false pass."""
    import itertools
    from types import SimpleNamespace

    import pytest

    from capybase.sibling_benchmark import (
        NEG_COINCIDENTAL, NegativeFixture, check_negative_fixture,
        harvest_corpus)

    def case(cid="c"):
        return SimpleNamespace(
            id=cid, path="m.py", base="x = 1\n",
            replayed="x = 2\n", current="x = 1\n",
            expected_resolved="x = 2\n")

    assert harvest_corpus([case()], limit=0)["manifest"]["cases"] == 0
    assert harvest_corpus(
        (case(f"c{i}") for i in range(3)),
        limit=1)["manifest"]["cases"] == 1
    for bad in (-1, True, 1.5):
        with pytest.raises(ValueError,
                           match="non-negative integer"):
            harvest_corpus([], limit=bad)
    # the abstention is an outcome (siteless, differing texts)
    m = harvest_corpus([case()], limit=None)["manifest"]
    assert m["outcomes"].get("abstained") == 1

    # a coincidental shape that ALSO forms a call family refuses
    # one identical pair repeated 3x as SEPARATE hunks (a single
    # site — the tier stays reuse_only) beside a varying-argument
    # call family (old(i) -> new(i), three sites): the repeated-
    # pair gate alone PASSED this shape; the family miner
    # generalizes it (common context between the hunks keeps the
    # diff from merging them — probed: sites=[(3, reuse_only)],
    # families=[independent 3])
    family_fixture = NegativeFixture(
        fixture_id="neg-coinc-family",
        negative_class=NEG_COINCIDENTAL,
        before="".join(
            f"ctx{i}()\nold_call({i})\nmid{i}()\npair_a()\n"
            for i in range(3)),
        after="".join(
            f"ctx{i}()\nnew_call({i})\nmid{i}()\npair_b()\n"
            for i in range(3)))
    ok, why = check_negative_fixture(family_fixture)
    assert not ok and "call family" in why
    # the existing brace-sweep fixture stays clean (no calls)
    from capybase.sibling_benchmark import all_negative_fixtures
    for fix in all_negative_fixtures():
        if fix.negative_class == NEG_COINCIDENTAL:
            got, reason = check_negative_fixture(fix)
            assert got, (fix.fixture_id, reason)
