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


#: libgit2-history: thirty-one cases were mined and each one's own tree was
#: built and given the family's suite; these four pass. The rest are in the
#: register, and this set keeps them from taking a live case with them.
LIBGIT2_LIVE = frozenset({
    "libgit2-history-0003", "libgit2-history-0004",
    "libgit2-history-0005", "libgit2-history-0007"})

#: laravel-history: 246 cases from 97 merge commits; every case of one merge
#: shares one tree, and one case of each merge was given the registered suite.
#: Three merges pass, and these are their 25 cases.
LARAVEL_LIVE = frozenset(
    [f"laravel-history-{n:04d}" for n in range(1, 7)]
    + [f"laravel-history-{n:04d}" for n in range(24, 43)])

#: flask-history: 74 cases from 51 merge commits, one case of each merge given
#: its suite. The registered suite needs the lock file that only the three
#: newest merges have; two merges pass, and these are their two cases.
FLASK_LIVE = frozenset({"flask-history-0001", "flask-history-0005"})

#: flask-history's numbering has gaps: 74 cases, numbered up to 0101.
FLASK_IDS = frozenset(
    f"flask-history-{n:04d}"
    for a, b in ((1, 8), (10, 10), (12, 12), (17, 21), (23, 25), (32, 37),
                 (39, 40), (42, 53), (55, 59), (64, 64), (66, 76), (78, 80),
                 (83, 87), (89, 92), (95, 101))
    for n in range(a, b + 1))

#: jsonc-history: 17 cases from 9 merge commits, one case of each merge given
#: its suite. Six merges pass; each of the other three is a case of its own.
JSONC_LIVE = frozenset(
    f"jsonc-history-{n:04d}" for a, b in ((1, 7), (10, 16))
    for n in range(a, b + 1))

#: fmt-history, clap-history and axum-history: one case of each merge given
#: its suite, 2026-11-26. Five of fmt's six cases pass, six of clap's
#: nineteen and eleven of axum's seventeen; the rest are in the register.
FMT_LIVE = frozenset(f"fmt-history-{n:04d}" for n in (1, 2, 4, 5, 6))
CLAP_LIVE = frozenset(f"clap-history-{n:04d}" for n in range(2, 8))
#: three of axum's merges need PostgreSQL's client library (libpq-dev) for a
#: workspace example
AXUM_LIVE = frozenset(
    f"axum-history-{n:04d}"
    for n in (2, 4, 5, 11, 13, 19, 20, 21, 22, 25, 26))
#: axum-history's numbering has gaps: 17 cases, numbered up to 0036.
AXUM_IDS = frozenset(
    f"axum-history-{n:04d}"
    for n in (2, 4, 5, 11, 13, 19, 20, 21, 22, 25, 26, 29, 32, 33, 34, 35, 36))
SMALL_LIVE = FMT_LIVE | CLAP_LIVE | AXUM_LIVE

#: sqlite-history: 133 cases from 106 merge commits, 2013 to 2026. One case
#: of each merge was given the suite its tree offers, the quick test target
#: or the tree's own `make test`. 57 merges pass, and these are their 70
#: cases.
SQLITE_LIVE = frozenset(
    f"sqlite-history-{n:04d}"
    for a, b in ((2, 2), (5, 10), (12, 14), (16, 18), (20, 21), (23, 23),
                 (25, 29), (33, 34), (38, 38), (41, 44), (46, 47), (49, 53),
                 (55, 61), (67, 68), (70, 70), (72, 72), (76, 77), (79, 83),
                 (90, 93), (97, 102), (105, 107), (111, 111), (125, 125),
                 (128, 128), (131, 131))
    for n in range(a, b + 1))

#: guzzle-history: 418 cases from 120 merge commits, 2012 to 2026. One case
#: of each merge was given the registered suite. 78 merges pass, and these
#: are their 298 cases.
GUZZLE_LIVE = frozenset(
    f"guzzle-history-{n:04d}"
    for a, b in ((1, 28), (34, 112), (116, 150), (152, 180), (182, 231),
                 (233, 241), (245, 302), (317, 321), (324, 324), (333, 336))
    for n in range(a, b + 1))
#: guzzle-history's numbering has gaps: 418 cases, numbered up to 0422.
GUZZLE_IDS = frozenset(f"guzzle-history-{n:04d}" for n in range(1, 423)) - frozenset({
    "guzzle-history-0232", "guzzle-history-0381", "guzzle-history-0391",
    "guzzle-history-0418"})


def test_register_ids_parse_from_the_fenced_block():
    """The register's machine-readable block parses to the judgment's
    seven ids (the 2026-11-19 classes A+B), the hundred of class C, the
    zenodo-hdiff family, and of each family measured since every case but
    the ones that pass on their own trees; no strays."""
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
    } | {f"zenodo-hdiff-{n:04d}" for n in range(1, 101)} | (
        {f"libgit2-history-{n:04d}" for n in range(1, 32)}
        - LIBGIT2_LIVE) | (
        {f"laravel-history-{n:04d}" for n in range(1, 247)}
        - LARAVEL_LIVE) | (FLASK_IDS - FLASK_LIVE) | (
        {f"jsonc-history-{n:04d}" for n in range(1, 18)}
        - JSONC_LIVE) | (
        {f"fmt-history-{n:04d}" for n in range(1, 7)}
        - FMT_LIVE) | (
        {f"clap-history-{n:04d}" for n in range(1, 20)}
        - CLAP_LIVE) | (AXUM_IDS - AXUM_LIVE) | (
        {f"sqlite-history-{n:04d}" for n in range(1, 134)}
        - SQLITE_LIVE) | (GUZZLE_IDS - GUZZLE_LIVE)
    assert not (LIBGIT2_LIVE | LARAVEL_LIVE | FLASK_LIVE | JSONC_LIVE
                | SMALL_LIVE | SQLITE_LIVE | GUZZLE_LIVE) & ids


def test_zenodo_hdiff_cases_have_no_repository_to_verify_in():
    """Class C's evidence, on the records themselves: every case of the
    family names no commit and no path, so no tree of a repository can be
    materialized for it."""
    import json
    import re
    from pathlib import Path
    realworld = (Path(__file__).resolve().parents[1]
                 / "extracted-testdata" / "realworld")
    files = sorted(realworld.glob("zenodo-hdiff-*.json"))
    if not files:  # the corpus is not tracked; a machine without it reads nothing
        return
    # zenodo-hdiff-0055 conflicted on a version line alone and is not in the
    # corpus any more; the register keeps its id as a refusal
    assert len(files) == 99
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        assert not d.get("merge_sha") and not d.get("conflict_path"), f.name
        num = re.fullmatch(r"zenodo-hdiff-(\d+)", d["id"]).group(1)
        assert re.fullmatch(r"conflict_0*" + str(int(num)) + r"\.py", d["path"]), f.name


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
