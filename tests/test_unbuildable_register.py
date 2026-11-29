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

#: libuv-history: 84 cases from 47 merge commits, 2011-12 to 2015-01. One case
#: of each merge was given the registered suite inside a terminal; 28 merges
#: pass, and these are their 49 cases.
LIBUV_LIVE = frozenset(
    f"libuv-history-{n:04d}"
    for a, b in ((1, 25), (28, 29), (33, 35), (37, 37), (45, 47), (54, 54),
                 (56, 59), (61, 61), (64, 66), (68, 68), (70, 70), (72, 72),
                 (82, 84))
    for n in range(a, b + 1))
#: libuv-history's numbering has gaps: 84 cases, numbered up to 0101.
LIBUV_IDS = frozenset(f"libuv-history-{n:04d}" for n in range(1, 102)) - frozenset(
    f"libuv-history-{n:04d}"
    for n in (36, 38, 39, 41, 43, 44, 49, 55, 60, 62, 67, 69, 71, 73, 74, 75, 93))

#: tokio-history: 25 cases from 17 merge commits, 2016-11 to 2026-05. One case
#: of each merge was given the registered suite, cargo test over the
#: workspace; four pass, and these are their four cases.
TOKIO_LIVE = frozenset(
    f"tokio-history-{n:04d}" for n in (7, 26, 87, 118))
#: tokio-history's numbering has gaps: 25 cases, numbered up to 0118.
TOKIO_IDS = frozenset(
    f"tokio-history-{n:04d}"
    for n in (7, 26, 37, 38, 42, 46, 54, 58, 83, 87, 98, 100, 106, 107, 108,
              109, 110, 111, 112, 113, 114, 115, 116, 117, 118))

#: sea-orm-history: 29 cases from 20 merge commits, 2021-05 to 2024-05. One
#: case of each merge was given the registered suite, cargo test over the
#: workspace; eleven pass, and these are their 15 cases.
SEA_ORM_LIVE = frozenset(
    f"sea-orm-history-{n:04d}"
    for a, b in ((3, 6), (14, 14), (17, 26)) for n in range(a, b + 1))
SEA_ORM_IDS = frozenset(f"sea-orm-history-{n:04d}" for n in range(1, 30))

#: serde-history: 45 cases from 23 merge commits, 2015-03 to 2025-09. One
#: case of each merge was given the registered suite, cargo test over the
#: workspace with today's rustc kept to warnings; ten pass, and these are
#: their 19 cases.
SERDE_LIVE = frozenset(f"serde-history-{n:04d}" for n in range(5, 24))
SERDE_IDS = frozenset(f"serde-history-{n:04d}" for n in range(1, 46))

#: nlohmann-json-history: 71 cases from 41 merge commits, 2015-01 to 2021-07.
#: One case of each merge was given the registered suite, which builds the
#: tests itself; twenty pass, and these are their 45 cases.
NLOHMANN_LIVE = frozenset(
    f"nlohmann-json-history-{n:04d}"
    for a, b in ((1, 34), (37, 39), (64, 71)) for n in range(a, b + 1))
NLOHMANN_IDS = frozenset(f"nlohmann-json-history-{n:04d}" for n in range(1, 72))

#: php-history: 177 cases from 147 merge commits, 2026-01 to 2026-09, numbered
#: with gaps. One case of each merge was given the registered suite on the
#: case's own tree; 135 merges pass, and these are their 162 cases.
PHP_LIVE = frozenset(
    f"php-history-{n:04d}"
    for a, b in ((1, 12), (17, 19), (22, 23), (25, 29), (34, 42), (47, 50),
                 (52, 55), (60, 70), (75, 84), (90, 92), (95, 112), (116, 116),
                 (119, 121), (123, 140), (145, 152), (154, 155), (160, 160),
                 (163, 167), (174, 175), (177, 181), (192, 196), (201, 203),
                 (206, 217), (219, 219), (226, 234), (237, 237), (239, 240),
                 (242, 243), (247, 247)) for n in range(a, b + 1))
PHP_IDS = frozenset(
    f"php-history-{n:04d}"
    for a, b in ((1, 12), (17, 29), (34, 42), (47, 55), (60, 70), (75, 84),
                 (89, 92), (95, 113), (116, 116), (119, 140), (145, 155),
                 (160, 160), (163, 167), (174, 181), (192, 196), (201, 203),
                 (206, 219), (226, 244), (247, 247)) for n in range(a, b + 1))

#: redis-history: 54 cases from 44 merge commits, 2010-03 to 2020-03. One case
#: of each merge was given the registered suite on the case's own tree, and
#: repeated where its suite holds a replication test; 22 merges pass, and
#: these are their 23 cases.
REDIS_LIVE = frozenset(
    f"redis-history-{n:04d}"
    for a, b in ((2, 2), (25, 25), (29, 31), (33, 34), (37, 37), (39, 46),
                 (48, 51), (53, 55)) for n in range(a, b + 1))
#: numbered from 0002; 54 cases in all
REDIS_IDS = frozenset(f"redis-history-{n:04d}" for n in range(2, 56))

#: duckdb-history: 508 cases from 190 merge commits, all of 2026. Seven are the
#: judgment of 2026-11-19's, whose files are gone. For now (the user's
#: direction of 2026-11-29) a case is picked only when an oracle of it is
#: measured to pass here: the human's resolution in the conflict's place, then
#: the registered build and suite. One case of each of 186 merges is being
#: given that measurement; the two cases not so given are over the
#: one-mebibyte guard. One merge is measured to pass, and these are its cases.
DUCKDB_LIVE = frozenset({"duckdb-history-0055", "duckdb-history-0056"})
#: numbered from 0001; 508 cases in all, numbered up to 0508
DUCKDB_IDS = frozenset(f"duckdb-history-{n:04d}" for n in range(1, 509))
#: the judgment of 2026-11-19's: listed under it, their files gone
DUCKDB_JUDGED = frozenset({
    "duckdb-history-0004", "duckdb-history-0117", "duckdb-history-0118",
    "duckdb-history-0129", "duckdb-history-0133", "duckdb-history-0134",
    "duckdb-history-0149"})


def test_register_ids_parse_from_the_fenced_block():
    """The register's machine-readable block parses to the judgment's
    seven ids (the 2026-11-19 classes A+B), the hundred of class C, the
    zenodo-hdiff family, of each family measured since every case but the
    ones that pass on their own trees, and of duckdb-history every case but
    those whose oracle is measured to pass; no strays."""
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import live_eval_realworld as lev
    ids = lev._unbuildable_ids()
    assert ids == (DUCKDB_IDS - DUCKDB_LIVE) | {
        f"zenodo-hdiff-{n:04d}" for n in range(1, 101)} | (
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
        - SQLITE_LIVE) | (GUZZLE_IDS - GUZZLE_LIVE) | (LIBUV_IDS - LIBUV_LIVE) | (
        TOKIO_IDS - TOKIO_LIVE) | (SEA_ORM_IDS - SEA_ORM_LIVE) | (
        SERDE_IDS - SERDE_LIVE) | (NLOHMANN_IDS - NLOHMANN_LIVE) | (
        PHP_IDS - PHP_LIVE) | (REDIS_IDS - REDIS_LIVE)
    assert DUCKDB_JUDGED <= ids
    assert not (LIBGIT2_LIVE | LARAVEL_LIVE | FLASK_LIVE | JSONC_LIVE
                | SMALL_LIVE | SQLITE_LIVE | GUZZLE_LIVE | LIBUV_LIVE
                | TOKIO_LIVE | SEA_ORM_LIVE | SERDE_LIVE | NLOHMANN_LIVE
                | PHP_LIVE | REDIS_LIVE | DUCKDB_LIVE) & ids


def test_a_withheld_duckdb_case_keeps_its_file():
    """The user's direction of 2026-11-29, for now: a case is picked only when
    an oracle of it is measured to pass here; the others are withheld from a
    draw, not removed. (Until 2026-11-26's direction they left whole, and the
    families measured before this day did.) Every duckdb-history case but the
    judgment's seven keeps its file, so a measurement that finds an oracle can
    return it to the draw without a restore."""
    from pathlib import Path
    realworld = (Path(__file__).resolve().parents[1]
                 / "extracted-testdata" / "realworld")
    if not realworld.is_dir():  # the corpus is not tracked; a machine without it reads nothing
        return
    gone = sorted(i for i in DUCKDB_IDS - DUCKDB_JUDGED
                  if not (realworld / f"{i}.json").exists())
    assert not gone, gone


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
