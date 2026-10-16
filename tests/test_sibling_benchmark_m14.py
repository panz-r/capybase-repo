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
    assert census.outcomes == {}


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
