"""The UNBUILDABLE register's harness-level enforcement (2026-11-19).

The user's directive: genuinely-unbuildable and harness-era-mix cases
(classes A and B of the judgment) carry no capability signal and are
excluded from evals. The marking is corpus/UNBUILDABLE.md (TRACKED —
the corpus data itself is gitignored, so the register cannot live
beside the cases); live_eval_realworld.load_cases skips registered
ids, refusing an EXPLICIT --case request loudly rather than silently
skipping it (the shard-4 subset-run hazard: exit=0 while a requested
case never ran).

Pins (parent-RED on both): the general draw excludes a registered id
even when its JSON sits in TESTDATA, and an explicit --case request
for a registered id is a loud SystemExit — never a silent absence.
"""


def test_register_ids_parse_from_the_fenced_block():
    """The register's machine-readable block parses to the judgment's
    seven ids (the 2026-11-19 classes A+B), no strays."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import live_eval_realworld as lev
    ids = lev._unbuildable_ids()
    assert ids == {
        "duckdb-history-0004", "duckdb-history-0117",
        "duckdb-history-0118", "duckdb-history-0129",
        "duckdb-history-0133", "duckdb-history-0134",
        "duckdb-history-0149",
    }


def test_load_cases_skips_registered_ids(monkeypatch, tmp_path):
    """A registered id sitting in TESTDATA never reaches the draw —
    parent-RED: before the register, load_cases returned every
    well-formed case."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import live_eval_realworld as lev

    def _case(cid):
        return {
            "id": cid, "dataset": "duckdb-history", "language": "cpp",
            "conflict_path": "src/x.cpp",
            "base": "a\n", "current": "b\n", "replayed": "c\n",
            "expected_resolved": "d\n", "marker_original": "<<<<<<<\n",
            "merge_sha": "0" * 40,
        }

    d = tmp_path / "realworld"
    d.mkdir()
    for cid in ("duckdb-history-0117", "duckdb-history-9999"):
        (d / f"{cid}.json").write_text(
            __import__("json").dumps(_case(cid)))
    monkeypatch.setattr(lev, "TESTDATA", d)
    got = [c.id for c in lev.load_cases()]
    assert got == ["duckdb-history-9999"]


def test_explicit_case_request_for_registered_id_refuses_loudly(
        monkeypatch, tmp_path, capsys):
    """--case of a registered id is SystemExit(2) with the register
    named — never a silent skip (parent-RED: it used to return [])."""
    import json
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import live_eval_realworld as lev

    d = tmp_path / "realworld"
    d.mkdir()
    payload = {
        "id": "duckdb-history-0117", "dataset": "duckdb-history",
        "language": "cpp", "conflict_path": "src/x.cpp",
        "base": "a\n", "current": "b\n", "replayed": "c\n",
        "expected_resolved": "d\n", "marker_original": "<<<<<<<\n",
        "merge_sha": "0" * 40,
    }
    (d / "duckdb-history-0117.json").write_text(json.dumps(payload))
    monkeypatch.setattr(lev, "TESTDATA", d)
    try:
        lev.load_cases(case_ids=["duckdb-history-0117"])
    except SystemExit as e:
        assert e.code == 2
        err = capsys.readouterr().err
        assert "UNBUILDABLE" in err and "duckdb-history-0117" in err
    else:
        raise AssertionError("explicit unbuildable --case must refuse")
