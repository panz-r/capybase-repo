#!/usr/bin/env python3
#
# fetch_mergeconflict_datasets.py — download open merge-conflict datasets and
# process them into usable capybase test cases.
#
# Method D (real-world conflict harvesting) infrastructure. This is the first
# dependency on external data: it downloads open datasets (Zenodo, etc.), walks
# each dataset's conflict representation, classifies conflicts by language,
# filters to Rust, and emits one JSON test case per Rust conflict under
# extracted-testdata/realworld/. corpus/realworld_loader.py reads those JSON
# cases (RR51-12: the 8d048856 corpus/pytest split moved it out of tests/;
# test_realworld_conflicts.py no longer exists).
#
# Everything this script writes (downloads/, external-datasets/,
# extracted-testdata/) is gitignored — regenerated on demand, never committed.
# The 325MB+ archives are too large for the repo and their licenses require
# attribution rather than redistribution, so a fresh clone has empty data dirs
# until someone runs this.
#
# Design: a DATASETS registry maps a dataset id -> (url, md5, extractor). Adding
# the next dataset is one registry entry + an extractor function. The first
# consumer is zenodo-hdiff (DOI 10.5281/zenodo.3751038, CC-BY 4.0): GitHub merge
# conflicts as per-folder A/O/B/M tuples (base / side-A / side-B / merged).
#
# The A/O/B/M -> capybase mapping:
#   O (base)           -> BASE
#   A                  -> CURRENT_UPSTREAM_SIDE
#   B                  -> REPLAYED_COMMIT_SIDE   (A/B direction is arbitrary for
#                                                a 3-way merge; documented here)
#   M (human merge)    -> the known-correct resolution (expected_resolved oracle)
# Authentic conflict markers are regenerated via `git merge-file` over A/O/B
# (NOT read from M), matching the synthetic catalog's build_markers approach.
#
# Usage:
#   .venv/bin/python scripts/fetch_mergeconflict_datasets.py                 # all
#   .venv/bin/python scripts/fetch_mergeconflict_datasets.py --dataset zenodo-hdiff
#   .venv/bin/python scripts/fetch_mergeconflict_datasets.py --list          # registry
#   DATA_ROOT=/path .venv/bin/python scripts/fetch_mergeconflict_datasets.py # custom root
#
# Idempotent + resumable: skips an already-downloaded (md5-verified) archive and
# an already-extracted tree, so re-running only re-processes when needed.

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# ---------------------------------------------------------------------------
# Paths (env-overridable). Defaults assume the script is at <repo>/scripts/.
# ---------------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = Path(__import__("os").environ.get("DATA_ROOT", REPO_ROOT))
DOWNLOADS = DATA_ROOT / "downloads"
EXTERNAL = DATA_ROOT / "external-datasets"
TESTDATA = DATA_ROOT / "extracted-testdata" / "realworld"


# ---------------------------------------------------------------------------
# Dataset registry. Each entry: id -> Dataset(url, md5, archive_name,
# extract_subdir, extractor_name, license, source_url).
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Dataset:
    """A harvestable conflict source. Two kinds:

    - ``"archive"``: a downloadable tarball of pre-collected conflicts (e.g. the
      Zenodo hdiff dataset). Fields: url, md5, archive_name, extract_subdir,
      extractor.
    - ``"git-history"``: a git repo whose resolved MERGE commits are mined for
      real-world conflicts (e.g. serde/tokio/clap). Fields: url (clone url),
      extract_subdir (clone dir), extractor, merge_limit (how many merges to
      scan). No md5 (history grows); no archive.
    """

    id: str
    kind: str  # "archive" | "git-history"
    url: str
    license: str
    source_url: str
    # archive-kind fields:
    md5: str = ""
    archive_name: str = ""
    # shared: where the extractor reads from under external-datasets/
    extract_subdir: str = ""
    # extractor function name in EXTRACTORS
    extractor: str = ""
    # git-history-kind fields:
    merge_limit: int = 200  # cap merge commits scanned (history can be huge)


DATASETS: dict[str, Dataset] = {
    "zenodo-hdiff": Dataset(
        id="zenodo-hdiff",
        kind="archive",
        url="https://zenodo.org/records/3751038/files/dataset-hdiff.tar.gz",
        md5="da8436fb47726c5d5a93c040183fbb84",
        archive_name="dataset-hdiff.tar.gz",
        extract_subdir="hdiff",
        extractor="hdiff_aobm",
        license="CC-BY-4.0",
        source_url="https://zenodo.org/records/3751038",
    ),
    "serde-history": Dataset(
        id="serde-history",
        kind="git-history",
        url="https://github.com/serde-rs/serde.git",
        extract_subdir="serde",
        extractor="git_history",
        license="MIT",
        source_url="https://github.com/serde-rs/serde",
        # S30+ (2026-11-19, the uniform raise): 200 scanned only recent
        # history; every git-history family now scans 2000 (the corpus
        # grows to availability instead of a per-family mint cap).
        merge_limit=2000,
    ),
    "sea-orm-history": Dataset(
        id="sea-orm-history",
        kind="git-history",
        url="https://github.com/SeaQL/sea-orm.git",
        extract_subdir="sea-orm",
        extractor="git_history",
        license="MIT",
        source_url="https://github.com/SeaQL/sea-orm",
        merge_limit=2000,
    ),
    # 19 cases from 9 merge commits, 2016 to 2025. Six pass on their own
    # tree; the other 13 are in corpus/UNBUILDABLE.md.
    "clap-history": Dataset(
        id="clap-history",
        kind="git-history",
        url="https://github.com/clap-rs/clap.git",
        extract_subdir="clap",
        extractor="git_history",
        license="MIT OR Apache-2.0",
        source_url="https://github.com/clap-rs/clap",
        merge_limit=2000,
    ),
    "tokio-history": Dataset(
        id="tokio-history",
        kind="git-history",
        url="https://github.com/tokio-rs/tokio.git",
        extract_subdir="tokio",
        extractor="git_history",
        license="MIT",
        source_url="https://github.com/tokio-rs/tokio",
        # The old 150 kept the scan tractable on a cold clone; the clone
        # is warm now (blob:none, cached) — 2000 matches every other
        # family (the uniform raise).
        merge_limit=2000,
    ),
    "requests-history": Dataset(
        id="requests-history",
        kind="git-history",
        url="https://github.com/psf/requests.git",
        extract_subdir="requests",
        extractor="git_history",
        license="Apache-2.0",
        source_url="https://github.com/psf/requests",
        merge_limit=2000,
    ),
    # 74 cases from 51 merge commits, 2010 to 2026. Two pass on their own
    # tree; the other 72 are in corpus/UNBUILDABLE.md.
    "flask-history": Dataset(
        id="flask-history",
        kind="git-history",
        url="https://github.com/pallets/flask.git",
        extract_subdir="flask",
        extractor="git_history",
        license="MIT",
        source_url="https://github.com/pallets/flask",
        merge_limit=2000,
    ),
    # 17 cases from 6 merge commits, 2024 to 2026. Eleven pass on their own
    # tree; the other 6 are in corpus/UNBUILDABLE.md.
    "axum-history": Dataset(
        id="axum-history",
        kind="git-history",
        url="https://github.com/tokio-rs/axum.git",
        extract_subdir="axum",
        extractor="git_history",
        license="MIT",
        source_url="https://github.com/tokio-rs/axum",
        merge_limit=2000,
    ),
    # --- C corpus (mined from real C projects). The mining machinery is
    # language-agnostic (classify_language already maps .c/.h -> "c"); these
    # entries just register C-bearing repos. C++ will have its own corpus suite.
    # merge_limit=2000: the default 200 scans only recent history, which is
    # biased toward CI/config/build merges. C projects have decades of
    # merge-commit-rich feature-branch history; the deeper scan taps core-C
    # conflicts (3-5x yield increase vs 200).
    "redis-history": Dataset(
        id="redis-history",
        kind="git-history",
        url="https://github.com/redis/redis.git",
        extract_subdir="redis",
        extractor="git_history",
        license="BSD-3-Clause",
        source_url="https://github.com/redis/redis",
        merge_limit=2000,
    ),
    # 17 cases from 9 merge commits, 2012 to 2020. Fourteen pass on their own
    # tree; the other three are in corpus/UNBUILDABLE.md.
    "jsonc-history": Dataset(
        id="jsonc-history",
        kind="git-history",
        url="https://github.com/json-c/json-c.git",
        extract_subdir="json-c",
        extractor="git_history",
        license="MIT",
        source_url="https://github.com/json-c/json-c",
        merge_limit=360,  # json-c has ~360 total merge commits; mine them all
    ),
    # 133 cases from 106 merge commits, 2013 to 2026. Seventy pass on their
    # own tree, under the quick test target or the tree's own `make test`;
    # the other 63 are in corpus/UNBUILDABLE.md.
    "sqlite-history": Dataset(
        id="sqlite-history",
        kind="git-history",
        url="https://github.com/sqlite/sqlite.git",
        extract_subdir="sqlite",
        extractor="git_history",
        license="Public Domain",
        source_url="https://github.com/sqlite/sqlite",
        merge_limit=2000,
    ),
    # --- C++ repos ---
    "nlohmann-json-history": Dataset(
        id="nlohmann-json-history",
        kind="git-history",
        url="https://github.com/nlohmann/json.git",
        extract_subdir="nlohmann-json",
        extractor="git_history",
        license="MIT",
        source_url="https://github.com/nlohmann/json",
        merge_limit=2000,
    ),
    "clickhouse-history": Dataset(
        id="clickhouse-history",
        kind="git-history",
        url="https://github.com/ClickHouse/ClickHouse.git",
        extract_subdir="clickhouse",
        extractor="git_history",
        license="Apache-2.0",
        source_url="https://github.com/ClickHouse/ClickHouse",
        merge_limit=2000,
    ),
    # 6 cases from 4 merge commits, 2018 to 2020. Five pass on their own
    # tree; the other is in corpus/UNBUILDABLE.md.
    "fmt-history": Dataset(
        id="fmt-history",
        kind="git-history",
        url="https://github.com/fmtlib/fmt.git",
        extract_subdir="fmtlib-fmt",
        extractor="git_history",
        license="MIT",
        source_url="https://github.com/fmtlib/fmt",
        merge_limit=2000,
    ),
    "protobuf-history": Dataset(
        id="protobuf-history",
        kind="git-history",
        url="https://github.com/protocolbuffers/protobuf.git",
        extract_subdir="protobuf",
        extractor="git_history",
        license="BSD-3-Clause",
        source_url="https://github.com/protocolbuffers/protobuf",
        merge_limit=2000,
    ),
    # ------------------------------------------------------------------
    # Sprint-27 corpus expansion — the 8 WINNERS (2 per language), selected
    # by extraction yield from a 32-repo probe/extraction evaluation
    # (fame slate yielded ~0: yield tracks merge culture, not activity;
    # tables in PLAN-LEDGER work log 2026-09-06). Non-winners removed;
    # re-add from the probe tables when a language needs depth.
    # ------------------------------------------------------------------
    "tikv-history": Dataset(
        id="tikv-history", kind="git-history",
        url="https://github.com/tikv/tikv.git",
        extract_subdir="tikv", extractor="git_history",
        license="Apache-2.0", source_url="https://github.com/tikv/tikv",
        merge_limit=2000,
    ),
    "polars-history": Dataset(
        id="polars-history", kind="git-history",
        url="https://github.com/pola-rs/polars.git",
        extract_subdir="polars", extractor="git_history",
        license="MIT", source_url="https://github.com/pola-rs/polars",
        merge_limit=2000,
    ),
    "cython-history": Dataset(
        id="cython-history", kind="git-history",
        url="https://github.com/cython/cython.git",
        extract_subdir="cython", extractor="git_history",
        license="Apache-2.0", source_url="https://github.com/cython/cython",
        merge_limit=2000,
    ),
    "scikit-learn-history": Dataset(
        id="scikit-learn-history", kind="git-history",
        url="https://github.com/scikit-learn/scikit-learn.git",
        extract_subdir="scikit-learn", extractor="git_history",
        license="BSD-3-Clause", source_url="https://github.com/scikit-learn/scikit-learn",
        merge_limit=2000,
    ),
    "php-history": Dataset(
        id="php-history", kind="git-history",
        url="https://github.com/php/php-src.git",
        extract_subdir="php-src", extractor="git_history",
        license="PHP-3.01", source_url="https://github.com/php/php-src",
        merge_limit=2000,
    ),
    # R3's php-surfaced prerequisite (the pilot): php-history is the
    # INTERPRETER'S OWN C TREE (all 150 cases anchor .c/.h — the php -l
    # step probe can never select). guzzle is a PHP-APPLICATION repo
    # (.php-dense, merged-PR history), so its conflicts anchor real
    # .php files — the corpus surface the S29-377 php -l entry was
    # built for. merge_limit modest for the pilot.
    # 418 cases from 120 merge commits, 2012 to 2026. 298 pass on their own
    # tree; the other 120 are in corpus/UNBUILDABLE.md.
    "guzzle-history": Dataset(
        id="guzzle-history", kind="git-history",
        url="https://github.com/guzzle/guzzle.git",
        extract_subdir="guzzle", extractor="git_history",
        license="MIT", source_url="https://github.com/guzzle/guzzle",
        merge_limit=2000,
    ),
    # The 2026-11-19 add (the user's "one new repo" directive;
    # probe-selected per the sprint-27 method — extraction yield
    # tracks merge culture, not activity: django and pandas probed
    # 0/150 conflicted merges (clean-merge cultures), symfony 13%
    # with 92 php conflict files at depth 150 alone and 42k merges
    # of runway — the strongest yield AND the deepest runway of the
    # slate, deepening the thinnest corpus language).
    "symfony-history": Dataset(
        id="symfony-history", kind="git-history",
        url="https://github.com/symfony/symfony.git",
        extract_subdir="symfony", extractor="git_history",
        license="MIT", source_url="https://github.com/symfony/symfony",
        merge_limit=2000,
    ),
    "libuv-history": Dataset(
        id="libuv-history", kind="git-history",
        url="https://github.com/libuv/libuv.git",
        extract_subdir="libuv", extractor="git_history",
        license="MIT", source_url="https://github.com/libuv/libuv",
        merge_limit=2000,
    ),
    "duckdb-history": Dataset(
        id="duckdb-history", kind="git-history",
        url="https://github.com/duckdb/duckdb.git",
        extract_subdir="duckdb", extractor="git_history",
        license="MIT", source_url="https://github.com/duckdb/duckdb",
        merge_limit=2000,
    ),
    # Added 2026-11-25 in the place of a family that could not build here.
    # Measured before it was entered: of its newest 400 merge commits, 9
    # hold a conflict in a C file or header that the admission filters take,
    # all in trees of 2024 and later; its newest tree builds in 110s at one
    # job with a peak of 319 MB and its own suite passes in 333s, with no
    # package installed and no network. The test suite builds by default.
    "libgit2-history": Dataset(
        id="libgit2-history", kind="git-history",
        url="https://github.com/libgit2/libgit2.git",
        extract_subdir="libgit2", extractor="git_history",
        license="GPL-2.0-only WITH Linking Exception",
        source_url="https://github.com/libgit2/libgit2",
        merge_limit=2000,
    ),
    # 9,593 merge commits. Of its newest 400, 97 hold the 246 conflicts in
    # PHP files that the admission filters take; 171 more of their conflicts
    # stated a version alone, which is not a case. All 246 are in the corpus;
    # 25 pass on their own tree, the rest are in corpus/UNBUILDABLE.md.
    "laravel-history": Dataset(
        id="laravel-history", kind="git-history",
        url="https://github.com/laravel/framework.git",
        extract_subdir="framework", extractor="git_history",
        license="MIT", source_url="https://github.com/laravel/framework",
        merge_limit=400,
    ),
}


# ---------------------------------------------------------------------------
# Download + extract (shared by all datasets).
# ---------------------------------------------------------------------------


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download(dataset: Dataset) -> Path:
    """Download the archive to downloads/ (md5-verified), skipping if present."""
    DOWNLOADS.mkdir(parents=True, exist_ok=True)
    dest = DOWNLOADS / dataset.archive_name
    if dest.exists() and md5_of(dest) == dataset.md5:
        print(f"  [skip] {dest.name} already downloaded (md5 ok)")
        return dest
    print(f"  [download] {dataset.url}")
    print(f"             -> {dest} ({_human_size(dataset)} ...)")
    # Stream to a temp file then rename, so a partial download isn't mistaken
    # for a complete one on re-run.
    tmp = dest.with_suffix(dest.suffix + ".part")
    with urllib.request.urlopen(dataset.url, timeout=120) as resp, tmp.open("wb") as out:
        shutil.copyfileobj(resp, out, length=1 << 20)
    actual_md5 = md5_of(tmp)
    if actual_md5 != dataset.md5:
        tmp.unlink(missing_ok=True)
        raise SystemExit(
            f"md5 mismatch for {dataset.archive_name}: expected {dataset.md5}, "
            f"got {actual_md5}. The archive may have been updated on the server."
        )
    tmp.rename(dest)
    print(f"  [done] {dest.name} ({dest.stat().st_size // (1 << 20)} MB)")
    return dest


#: RR42-11 (RF-876): the extraction's integrity manifest — the archive's
#: md5 and the extracted file count, written only after a COMPLETE
#: extraction (download()'s md5 gate is the in-file exemplar).
_EXTRACT_MANIFEST = ".capybase-extract.json"


def _extracted_file_count(dest: Path) -> int:
    return sum(1 for p in dest.rglob("*")
               if p.is_file() and p.name != _EXTRACT_MANIFEST)


def _extraction_complete(dataset: Dataset, dest: Path) -> bool:
    try:
        manifest = json.loads((dest / _EXTRACT_MANIFEST).read_text())
    except (OSError, ValueError):
        return False
    return (isinstance(manifest, dict)
            and manifest.get("md5") == dataset.md5
            and manifest.get("files") == _extracted_file_count(dest))


def extract(dataset: Dataset) -> Path:
    """Extract the archive to external-datasets/<extract_subdir>/.

    RR42-11: the skip gate checks the integrity MANIFEST, not presence
    — `any(dest.iterdir())` skipped an interrupted or truncated
    extraction forever ("[skip] already extracted" over a missing
    folder, on every re-run). An incomplete dest (no manifest, a
    different archive md5, a file count that differs) is removed and
    re-extracted from the md5-verified archive; a pre-manifest
    extraction re-extracts once."""
    archive = DOWNLOADS / dataset.archive_name
    dest = EXTERNAL / dataset.extract_subdir
    if dest.exists() and _extraction_complete(dataset, dest):
        print(f"  [skip] {dest} already extracted (manifest ok)")
        return dest
    if dest.exists():
        print(f"  [re-extract] {dest} incomplete or unverified "
              f"(no matching {_EXTRACT_MANIFEST})")
        shutil.rmtree(dest)
    EXTERNAL.mkdir(parents=True, exist_ok=True)
    print(f"  [extract] {archive.name} -> {dest}")
    with tempfile.TemporaryDirectory(dir=EXTERNAL) as td:
        with tarfile.open(archive, "r:gz") as tar:
            # RR46-48: the filter PINNED (PEP 706 'data' — the default
            # is fully-trusted on <=3.13 for an EXTERNAL download)
            tar.extractall(td, filter="data")  # noqa: S202
        # The tarball's top-level dir may differ from extract_subdir; rename.
        extracted_top = [p for p in Path(td).iterdir() if p.is_dir()]
        if len(extracted_top) == 1 and not dest.exists():
            extracted_top[0].rename(dest)
        else:
            dest.mkdir(parents=True, exist_ok=True)
            for p in Path(td).iterdir():
                shutil.move(str(p), str(dest / p.name))
    (dest / _EXTRACT_MANIFEST).write_text(json.dumps(
        {"archive": dataset.archive_name, "md5": dataset.md5,
         "files": _extracted_file_count(dest)}))
    print(f"  [done] extracted to {dest}")
    return dest


def clone_repo(dataset: Dataset) -> Path:
    """Clone a git-history dataset (blob-filtered, no checkout) for mining.

    Uses ``--filter=blob:none`` so only the blobs the extractor reads (via
    ``git show <commit>:<path>``) are fetched on demand — a full serde clone is
    under a second vs. hundreds of MB for a full checkout. Idempotent: skips an
    already-cloned repo.
    """
    dest = EXTERNAL / dataset.extract_subdir
    if dest.exists() and (dest / ".git").exists():
        print(f"  [skip] {dest} already cloned")
        return dest
    EXTERNAL.mkdir(parents=True, exist_ok=True)
    print(f"  [clone] {dataset.url}")
    print(f"          -> {dest} (blob-filtered, no checkout)")
    subprocess.run(
        ["git", "clone", "--quiet", "--filter=blob:none", "--no-checkout",
         dataset.url, str(dest)],
        check=True, capture_output=True,
        stdin=subprocess.DEVNULL,   # RR46-47's own seat (the review
        timeout=3600,               # pass catch: _git was belted, the
    )                               # CLONE itself was not — a credential
    # prompt hung here unbounded; 3600s matches the refetch prepare
    print(f"  [done] cloned to {dest}")
    return dest


def fetch(dataset: Dataset) -> Path:
    """Acquire a dataset's raw data, dispatching by kind.

    archive       -> download() + extract()
    git-history   -> clone_repo()
    Returns the path the extractor should read from.
    """
    if dataset.kind == "archive":
        download(dataset)
        return extract(dataset)
    if dataset.kind == "git-history":
        return clone_repo(dataset)
    raise ValueError(f"unknown dataset kind: {dataset.kind}")


def _human_size(dataset: Dataset) -> str:
    """A best-effort size hint for the download progress line.

    We don't know an archive's size without a HEAD request (and a HEAD would
    itself fetch headers per run), so we hint from the known datasets. Only
    ``"archive"`` datasets are downloaded (git-history datasets clone), so this
    is consulted solely from :func:`download` for archive-kind entries.
    """
    # We don't know the size without a HEAD; hint from known datasets.
    return "~325MB" if "hdiff" in dataset.archive_name else "(unknown size)"


# ---------------------------------------------------------------------------
# Language classification (shared). Tries tree-sitter, falls back to heuristics.
# ---------------------------------------------------------------------------

_EXT_LANG = {
    ".rs": "rust", ".py": "python", ".hs": "haskell", ".java": "java",
    ".js": "javascript", ".ts": "typescript", ".go": "go", ".c": "c",
    ".cpp": "cpp", ".h": "c", ".hpp": "cpp", ".cs": "csharp", ".rb": "ruby",
    ".scala": "scala", ".kt": "kotlin", ".swift": "swift", ".m": "objc",
    ".php": "php",
    # C++ extensions (Google style + others). Mostly relevant for the future
    # C++ corpus; pure-C repos use .c/.h exclusively.
    ".cc": "cpp", ".cxx": "cpp", ".hh": "cpp",
}


def classify_language(text: str, hint_path: str = "") -> str | None:
    """Best-effort language classification of a source snippet.

    Priority: (1) extension of hint_path, (2) content heuristics. Returns a
    language string or None. The dataset's A/O/B/M files carry no extension, so
    content heuristics are the primary signal — but the heuristic keys off
    strong syntactic markers (fn/let-mut/pub for Rust, def/import for Python,
    module/:: for Haskell) rather than weak keyword overlap.
    """
    if hint_path:
        from pathlib import PurePosixPath

        ext = PurePosixPath(hint_path).suffix.lower()
        if ext in _EXT_LANG:
            return _EXT_LANG[ext]
    # Content heuristics (ordered by distinctiveness). PHP first: the
    # `<?php` open tag is the strongest marker in the set, and without
    # it the haskell rule's weak ``data``/``where`` pair swallowed
    # .php text (guzzle's misclassification — the R3 pilot's find).
    if "<?php" in text:
        return "php"
    if any(
        pat in text
        for pat in ("fn main(", "fn ", "pub fn ", "let mut ", "impl ", "use std::", "-> u32", "extern crate")
    ) and "def " not in text[:200]:
        return "rust"
    if "def " in text or "import " in text and "self." in text:
        return "python"
    if "module " in text and (":: " in text or "::\n" in text) or "data " in text and "where" in text:
        return "haskell"
    if "public class " in text or "System.out" in text:
        return "java"
    if "func " in text and "package " in text:
        return "go"
    return None


# ---------------------------------------------------------------------------
# Extractor: zenodo-hdiff (A/O/B/M folder tuples).
# ---------------------------------------------------------------------------


@dataclass
class ConflictTuple:
    """One A/O/B/M conflict from the hdiff dataset."""

    folder: Path
    base: str      # O
    current: str   # A
    replayed: str  # B
    merged: str    # M (human resolution)
    language: str | None  # classified from folder/extension/content
    # git-history provenance (empty for archive datasets). ``merge_sha`` is the
    # resolved merge commit M; ``conflict_path`` is the repo-relative path of
    # the conflicting file. Together they let a test check the repo out at M and
    # run the real toolchain against the committed human merge.
    merge_sha: str = ""
    conflict_path: str = ""


def _match_aobm(folder: Path) -> tuple[Path, Path, Path, Path] | None:
    """Find the A/O/B/M files in ``folder`` (extension-bearing: A.py, M.rs...).

    The hdiff dataset names them ``A.<ext>``, ``O.<ext>``, ``B.<ext>``,
    ``M.<ext>`` (NOT bare A/O/B/M). Returns the four paths or None if any is
    missing.
    """
    def find(prefix: str) -> Path | None:
        hits = [p for p in folder.iterdir() if p.is_file() and p.name.split(".")[0] == prefix]
        return hits[0] if hits else None

    a, o, b, m = find("A"), find("O"), find("B"), find("M")
    if not (a and o and b and m):
        return None
    return (a, o, b, m)


def iter_hdiff_conflicts(root: Path):
    """Yield ConflictTuples from the hdiff tree.

    Layout: ``<root>/conflicts-<lang>/<repo>-<sha>-<sha>/{A,O,B,M}.<ext>`` (plus
    ``parse-error-<lang>/`` variants). We walk every directory that holds all
    four A/O/B/M files. Language is inferred from (1) the file extension, then
    (2) the ``conflicts-<lang>``/``parse-error-<lang>`` ancestor dir, then (3)
    content heuristics. The two top-level category dirs (``conflicts-*`` vs
    ``parse-error-*``) distinguish real conflicts from un-parseable merges; we
    process only ``conflicts-*``.
    """
    # Collect conflict folders: any dir containing A.*/O.*/B.*/M.* under a
    # `conflicts-<lang>` ancestor (skip `parse-error-*`).
    for d in sorted(root.rglob("A.*")):
        if not d.is_file():
            continue
        folder = d.parent
        parts = {p.name for p in folder.parents} | {folder.name}
        # Only the conflicts-* category (real conflicts), not parse-error-*.
        if not any(p.startswith("conflicts-") for p in parts):
            continue
        tup = _match_aobm(folder)
        if tup is None:
            continue
        a, o, b, m = tup
        # Language: FILE EXTENSION first (authoritative — the dataset names files
        # A.<ext>), then the conflicts-<lang> ancestor dir, then content
        # heuristics. Content heuristics alone misclassify (Clojure `(defn ...)`
        # contains the substring `fn `, tripping the Rust rule), so they're the
        # last resort, never the first.
        ext = m.suffix.lower().lstrip(".")
        lang = _EXT_LANG.get(f".{ext}") if ext else None
        if lang is None:
            for anc in [folder, *folder.parents]:
                if anc.name.startswith("conflicts-"):
                    lang = _LANG_FROM_CATEGORY.get(anc.name[len("conflicts-"):])
                    break
        if lang is None:
            lang = classify_language(m.read_text(encoding="utf-8", errors="replace"))
        try:
            yield ConflictTuple(
                folder=folder,
                base=o.read_text(encoding="utf-8", errors="replace"),
                current=a.read_text(encoding="utf-8", errors="replace"),
                replayed=b.read_text(encoding="utf-8", errors="replace"),
                merged=m.read_text(encoding="utf-8", errors="replace"),
                language=lang,
            )
        except OSError:
            continue


# Map the hdiff category-dir language suffix to a canonical language string.
# The dataset uses these six; a future Rust dataset would add "rs" -> "rust".
_LANG_FROM_CATEGORY = {
    "py": "python", "js": "javascript", "java": "java", "clj": "clojure",
    "lua": "lua", "sh": "shell", "rs": "rust", "go": "go", "rb": "ruby",
    "hs": "haskell", "c": "c", "cpp": "cpp",
}


EXTRACTORS = {
    "hdiff_aobm": iter_hdiff_conflicts,
    "git_history": None,  # set below (needs the function defined first)
}


# ---------------------------------------------------------------------------
# Extractor: git-history mining (serde / tokio / clap ...). Reconstructs real
# conflicts from resolved merge commits — the path revealed by the
# jinu-jang/conflict-collection toolkit. No dependency: reuses git plumbing
# (git show <commit>:<path>, git merge-base, git merge-tree) + our build_markers.
# ---------------------------------------------------------------------------


def _git(repo: Path, *args: str, binary: bool = False) -> subprocess.CompletedProcess:
    """Run a git command in ``repo``, returning the CompletedProcess.

    ``check=False``: callers interpret per-command exit codes (e.g. merge-tree
    exits 1 on conflict, which is the success case here).

    Uses ``errors="replace"`` in text mode so non-UTF-8 bytes in git output
    (binary blobs, non-UTF-8 encodings in old history) don't crash the miner
    with UnicodeDecodeError. Surfaced mining sqlite's deep history: a binary
    blob caused 'utf-8' codec to fail on byte 0xf8.
    """
    # s27-84: hermetic + locale-stable — a global merge.conflictStyle
    # changed every emitted marker_original (machine-dependent corpus
    # bytes), and localized git broke the CONFLICT-line parses (silent
    # zero-yield). Same isolation as the test shims.
    import os as _os
    env = dict(_os.environ)
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["LC_ALL"] = "C"
    env["GIT_PAGER"] = "cat"
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, text=not binary, env=env,
        # RR46-47: the production trio's remaining legs — DEVNULL (a
        # credential prompt must never hang the miner) and a timeout (a
        # blob:none `git show` lazy-fetches over the network; that must
        # not run unbounded)
        stdin=subprocess.DEVNULL, timeout=600,
        **({} if binary else {"errors": "replace"}),
    )


class MiningGitError(RuntimeError):
    """RR42-11: a mining git leg FAILED (a broken clone, a corrupt or
    unfetchable object) — distinct from ABSENCE, which is a value."""


@dataclass(frozen=True)
class MiningRefusal:
    """RR42-11: one merge/path the miner could not read — yielded by
    the git-history extractor so process() names and counts it,
    never folded into "absent" or "no conflicts"."""

    merge_sha: str
    path: str
    reason: str


def _show_blob(repo: Path, ref: str, path: str) -> str | None:
    """``git show <ref>:<path>`` content, or None if the path is absent at ref.

    Absent = added or deleted on one side (a delete/modify conflict); we skip
    those for round 1 (they need delete-aware handling) and only mine
    modify/modify conflicts where all three of O/P1/P2 exist.

    RR42-11: absence is decided from the TREE (``ls-tree`` — trees are
    local in the blob:none clone, so no lazy fetch), and a failed READ
    of a present blob raises MiningGitError. The old any-rc-is-None
    read folded a transport failure inside ``git show`` (the blobless
    clone's lazy fetch) into ABSENCE: a modify/modify conflict whose
    base read failed was admitted as add/add with a fabricated "" base.
    """
    lt = _git(repo, "ls-tree", "-z", ref, "--", path)
    if lt.returncode != 0:
        raise MiningGitError(
            f"ls-tree {ref[:12]} failed (rc {lt.returncode}): "
            f"{(lt.stderr or '').strip()[:160]}")
    entry = (lt.stdout or "").split("\0", 1)[0]
    if not entry:
        return None
    meta = entry.split("\t", 1)[0].split()
    if len(meta) < 2 or meta[1] != "blob":
        return None  # a tree or gitlink at the path — no file text
    proc = _git(repo, "show", f"{ref}:{path}", binary=False)
    if proc.returncode != 0:
        raise MiningGitError(
            f"show {ref[:12]}:{path} failed (rc {proc.returncode}): "
            f"{(proc.stderr or '').strip()[:160]}")
    return proc.stdout


def _conflicted_files(repo: Path, p1: str, p2: str) -> list[str]:
    """The files that genuinely conflict when merging P1 and P2.

    Uses ``git merge-tree --write-tree --name-only``: exits 0 on a clean merge,
    1 on conflict. On conflict, stdout's first line is the would-be tree sha;
    subsequent lines name conflicted files (and some informational lines). We
    extract the actual file paths from ``CONFLICT (content): Merge conflict in
    <path>`` lines — the unambiguous, real conflict markers. RR42-11: any
    other exit is a FAILURE (raised), never "no conflicted files".
    """
    proc = _git(repo, "merge-tree", "--write-tree", "--name-only", p1, p2)
    if proc.returncode == 0:
        return []  # clean merge, no conflict
    if proc.returncode != 1:
        raise MiningGitError(
            f"merge-tree failed (rc {proc.returncode}): "
            f"{(proc.stderr or '').strip()[:160]}")
    files: list[str] = []
    for line in (proc.stdout or "").splitlines():
        # "CONFLICT (content): Merge conflict in <path>"
        if line.startswith("CONFLICT") and "Merge conflict in " in line:
            path = line.split("Merge conflict in ", 1)[1].strip()
            if path:
                files.append(path)
    return files


def iter_git_history_conflicts(root: Path, *, merge_limit: int = 200):
    """Yield ConflictTuples mined from a repo's resolved merge commits.

    Walks merge commits (``git rev-list --merges``), and for each, runs
    ``git merge-tree`` to find files that genuinely conflicted. For each
    conflicting file present in all three of O(merge-base)/P1/P2 (modify/modify),
    reconstructs the four versions via ``git show`` and yields a ConflictTuple
    with the human merge (M) as ``merged`` and language classified by extension.

    ``merge_limit`` caps how many merges we scan (history can be huge). Real
    merge conflicts over real code are the point: the markers are regenerated by
    ``build_markers`` downstream from O/P1/P2.

    RR42-11: every mining git leg is rc-checked. A failed rev-list (a
    broken clone) RAISES MiningGitError — it used to read as zero merges,
    "no conflicts found", exit 0. A failed per-merge or per-path leg
    yields a MiningRefusal (named and counted by process()).
    """
    proc = _git(root, "rev-list", "--merges", f"--max-count={merge_limit}", "HEAD")
    if proc.returncode != 0:
        raise MiningGitError(
            f"rev-list failed (rc {proc.returncode}): "
            f"{(proc.stderr or '').strip()[:160]}")
    merges = [m for m in proc.stdout.splitlines() if m.strip()]
    for m in merges:
        r1 = _git(root, "rev-parse", f"{m}^1")
        r2 = _git(root, "rev-parse", f"{m}^2")
        if r1.returncode != 0 or r2.returncode != 0:
            yield MiningRefusal(m, "", "rev-parse of the merge parents failed")
            continue
        p1, p2 = r1.stdout.strip(), r2.stdout.strip()
        mb = _git(root, "merge-base", p1, p2)
        if mb.returncode == 1 and not mb.stdout.strip():
            continue  # no common ancestor (unrelated histories)
        if mb.returncode != 0:
            yield MiningRefusal(
                m, "", f"merge-base failed (rc {mb.returncode})")
            continue
        base = mb.stdout.strip()
        try:
            paths = _conflicted_files(root, p1, p2)
        except MiningGitError as exc:
            yield MiningRefusal(m, "", str(exc))
            continue
        for path in paths:
            # Reconstruct the file on all sides. modify/modify: all three of
            # base/P1/P2 have the file. add/add: base lacks the file (o is None)
            # but both sides added it — a legitimate conflict shape the resolver
            # handles (entity_disjoint). Admit add/add with base="" so
            # build_markers produces the conflict block. Still skip delete/delete
            # and one-sided add/delete (a side or the merge result is missing).
            try:
                o = _show_blob(root, base, path)
                a = _show_blob(root, p1, path)
                b = _show_blob(root, p2, path)
                merged = _show_blob(root, m, path)
            except MiningGitError as exc:
                yield MiningRefusal(m, path, str(exc))
                continue
            if a is None or b is None or merged is None:
                continue  # delete/delete or one-sided add/delete — no 3-way text
            base_text = o if o is not None else ""  # add/add: empty base
            lang = classify_language(merged, hint_path=path)
            yield ConflictTuple(
                folder=root,
                base=base_text, current=a, replayed=b, merged=merged,
                language=lang,
                merge_sha=m,
                conflict_path=path,
            )


# Register now that it's defined.
EXTRACTORS["git_history"] = iter_git_history_conflicts


# ---------------------------------------------------------------------------
# Authentic marker generation (mirrors tests/rust_conflict_catalog.build_markers).
# ---------------------------------------------------------------------------


def build_markers(base: str, current: str, replayed: str) -> str | None:
    """Run ``git merge-file`` over the three sides; return the marker-marked
    text, or None if they merge cleanly (no conflict).

    A real-world conflict tuple SHOULD conflict (that's why it's in the
    dataset), but a clean merge is possible if the dataset records a tuple where
    A and B touched disjoint regions. We skip those — there's no conflict to
    resolve.

    RR42-13: routed through the hardened ``_git`` — the s27-84 isolation
    ITS OWN COMMENT names, three functions up, while this seat ran bare:
    a global ``merge.conflictStyle = diff3`` put a ``|||||||`` base
    section into ``marker_original`` (machine-dependent corpus bytes),
    and localized git broke nothing here only by luck. The exit window
    is git's documented contract: 0 clean, 1-127 the CONFLICT COUNT,
    anything else a failure (raised — an infra error used to land in
    the conflict branch as empty stdout, which admit_case mislabeled
    ``empty_markers``: an infra error counted as a corpus-quality stat).
    """
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        subprocess.run(["git", "init", "-q"], cwd=d, check=True, capture_output=True)
        (d / "O").write_text(base)
        (d / "B").write_text(replayed)
        cur = d / "A"
        cur.write_text(current)
        proc = _git(d, "merge-file", "-p", "A", "O", "B")
        if proc.returncode == 0:
            return None  # clean merge, no conflict
        if proc.returncode < 0 or proc.returncode > 127:
            raise MiningGitError(
                f"merge-file failed (rc {proc.returncode}): "
                f"{(proc.stderr or '').strip()[:160]}")
        return proc.stdout


# ---------------------------------------------------------------------------
# S30-177: gitattribute-aware extraction. The miner's merge-file runs in a
# BARE temp dir (attribute-blind) while the eval harness materializes via a
# real `git rebase` inside the tree extracted at merge_sha — which carries
# the era's .gitattributes. A project's own merge policy (clickhouse's
# SettingsChangesHistory.cpp merge=union) can resolve the rebase cleanly BY
# DESIGN, and the case then SAFE_SKIPs forever (12 such corpus cases; three
# trial firings before the class was found). The gates below reject those
# at EXTRACTION time.
# ---------------------------------------------------------------------------

#: The built-in merge drivers that auto-resolve without markers. Custom
#: driver names are INERT under the harness's hermetic env
#: (GIT_CONFIG_GLOBAL=/dev/null; `git archive` exports trees without repo
#: config), and — verified empirically on git 2.53 — ``merge=ours`` does
#: NOT auto-resolve a cherry-pick/rebase (only a true merge), so only
#: ``union`` can make the harness's rebase clean. Anything else is the
#: reproduction gate's call.
_AUTO_RESOLVING_DRIVERS = ("union",)

_ERA_ATTRS_CACHE: dict[tuple[str, str], dict[str, str]] = {}


def era_attributes(root: Path, merge_sha: str) -> dict[str, str]:
    """Every ``.gitattributes`` file in the tree at ``merge_sha``, keyed by
    its repo-relative path. Era-correct by construction: the harness's
    materialization extracts the tree AT the merge, so the attributes that
    govern the rebase are THIS tree's, not HEAD's (an attribute added after
    the merge must not reject the older case — and vice versa). Cached per
    (clone, sha) so one merge's files share a single ls-tree.
    """
    key = (str(root), merge_sha)
    if key in _ERA_ATTRS_CACHE:
        return _ERA_ATTRS_CACHE[key]
    attrs: dict[str, str] = {}
    r = _git(root, "ls-tree", "-r", "--name-only", merge_sha)
    if r.returncode == 0:
        for line in r.stdout.splitlines():
            if line.endswith(".gitattributes"):
                s = _git(root, "show", f"{merge_sha}:{line}")
                if s.returncode == 0:
                    attrs[line] = s.stdout
    _ERA_ATTRS_CACHE[key] = attrs
    return attrs


def merge_driver_for(era_attributes: dict[str, str],
                     conflict_path: str) -> str | None:
    """The auto-resolving merge driver (``union``/``ours``) the era's
    .gitattributes declare for ``conflict_path``, or None. Patterns are
    matched relative to each .gitattributes' own directory (git's rule);
    fnmatch semantics (git's glob). Pure — pinned directly."""
    import fnmatch as _fnm
    import posixpath as _pp

    for ga_path, text in era_attributes.items():
        base_dir = _pp.dirname(ga_path)
        if base_dir:
            if not conflict_path.startswith(base_dir + "/"):
                continue
            target = conflict_path[len(base_dir) + 1:]
        else:
            target = conflict_path
        for line in text.splitlines():
            line = line.strip()
            if "merge=" not in line or line.startswith("#") or not line:
                continue
            pattern = line.split()[0]
            rest = line[len(pattern):]
            if "merge=" not in rest:
                continue
            driver = rest.split("merge=")[1].split()[0]
            if driver in _AUTO_RESOLVING_DRIVERS and _fnm.fnmatch(
                    target, pattern):
                return driver
    return None


def materializes_as_conflict(
    base: str, current: str, replayed: str, conflict_path: str,
    era_attributes: dict[str, str],
) -> bool:
    """S30-177's authoritative gate: reproduce the harness's materialization
    — three commits over the case file at its REAL path, inside a tree
    carrying the era's ``.gitattributes`` files, then a real ``git rebase``
    — and require it to leave conflict markers in the file.

    Catches the union/ours driver class, the could-not-apply/no-markers
    shape (the S29-130 class), and any ``text``/``eol`` normalization
    divergence between merge-file and the attributed rebase — everything
    that makes a mined conflict un-presentable by the harness.
    """
    with tempfile.TemporaryDirectory(prefix="matconf-") as td:
        repo = Path(td) / "r"
        repo.mkdir()
        _git(repo, "init", "-q", "-b", "main")
        # _git's env nukes global/system config; repo-local identity works.
        _git(repo, "config", "user.email", "mine@example.com")
        _git(repo, "config", "user.name", "miner")
        for ga_path, text in era_attributes.items():
            p = repo / ga_path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        target = repo / conflict_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(base, encoding="utf-8")

        def _step(*args: str) -> bool:
            return _git(repo, *args).returncode == 0

        # FAILOPEN on synth-infra trouble: a commit that didn't take makes
        # the rebase's verdict garbage, and a garbage FALSE would silently
        # drop a case from the corpus. Admit on infra failure — the
        # runtime SAFE_SKIP remains the honest net for anything real.
        if not (_step("add", "-A") and _step("commit", "-q", "-m", "base")
                and _step("checkout", "-q", "-b", "current")):
            print("  [materializes] synth infra failure (base); admitting")
            return True
        target.write_text(current, encoding="utf-8")
        if not (_step("add", "-A") and _step("commit", "-q", "-m", "current")
                and _step("checkout", "-q", "main")
                and _step("checkout", "-q", "-b", "replayed")):
            print("  [materializes] synth infra failure (current); admitting")
            return True
        target.write_text(replayed, encoding="utf-8")
        if not (_step("add", "-A") and _step("commit", "-q", "-m", "replayed")
                and _step("checkout", "-q", "replayed")):
            print("  [materializes] synth infra failure (replayed); admitting")
            return True
        r = _git(repo, "rebase", "current")
        if r.returncode == 0:
            return False  # resolved cleanly — the harness has nothing to do
        try:
            return "<<<<<<<" in target.read_text(
                encoding="utf-8", errors="replace")
        except OSError:
            return False


# ---------------------------------------------------------------------------
# Process one dataset -> Rust JSON cases + language histogram.
# ---------------------------------------------------------------------------


# File extension per language for emitted case paths.
_LANG_EXT = {"rust": "rs", "python": "py", "javascript": "js", "java": "java",
             "clojure": "clj", "lua": "lua", "shell": "sh", "go": "go",
             "ruby": "rb", "haskell": "hs", "c": "c", "cpp": "cpp"}

#: Source-file extensions admitted into the corpus. The conflict's REAL path
#: (``conflict_path``, from the mined repo) must match — the synthetic
#: ``conflict_NNNN.lang`` path always would. Catches binary artifacts that
#: content heuristics misclassify (gettext ``.mo`` catalogs classified as
#: "python").
_SOURCE_EXTS = {
    ".py", ".pyx", ".pxd",           # python / cython
    ".rs",                            # rust
    ".c", ".h",                       # c
    ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".inl",  # c++
    ".php",                           # php applications (R3's surfaced set)
}


def _parses_as_py3(source: str) -> bool:
    """True when ``source`` parses under the CURRENT python. False for
    python-2-era code (``print x``) — the language-era corpus filter: the
    live gate is py_compile on python3, so a py2 oracle can never pass and
    pollutes the denominator (scikit-0090's oracle fails py_compile; 38/468
    new-corpus python cases carry py2-style prints — the s27-prelim census).
    """
    try:
        import ast as _ast
        _ast.parse(source)
        return True
    except (SyntaxError, ValueError, RecursionError):
        return False


def _content_hash(base: str, current: str, replayed: str, merged: str) -> str:
    """The corpus's content identity — the miner's own duplicate-rejection
    hash. Shared by admit_case's dedup and S30-177's ID preservation so the
    two can never disagree about what "the same case" means."""
    import hashlib as _hl
    return _hl.sha1(
        ("\x00".join((base, current, replayed, merged))).encode(
            "utf-8", "replace")
    ).hexdigest()


#: The tail of a version line once its name has been read: a literal value
#: (a quoted string, a number, a parenthesized group of them), an optional
#: semicolon, and an optional comment.
_VERSION_TAIL = (
    r"""\s*(?:"[^"\n]*"|'[^'\n]*'|\(?[\dA-Za-z_.+*~\s,-]*\)?)"""
    r"""\s*;?\s*(?://[^\n]*|/\*[^\n]*|\#[^\n]*)?$""")

#: A line that assigns something under a name of its own. The tokens before
#: the name are what a language puts in front of one: modifiers, a type.
_ASSIGNED_NAME = re.compile(
    r"^\s*(?:(?:[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*[*&]*|public|private|protected"
    r"|static|final|const|var|our|my|let|readonly|export|constexpr)\s+)*"
    r"[$@%]?([A-Za-z_]\w*)"
    r"\s*(?::\s*[^=;\n]+)?=" + _VERSION_TAIL)

#: The same line as a preprocessor define.
_DEFINED_NAME = re.compile(
    r"^\s*\#\s*define\s+([A-Za-z_]\w*)"
    r"\s+(?:\"[^\"\n]*\"|'[^'\n]*'|[\dA-Za-z_.+*~()\-]+)"
    r"\s*(?://[^\n]*|/\*[^\n]*)?$")

#: A version given as the value under a version key: ``'version' => '1.2'``.
_VERSION_ENTRY = re.compile(
    r"^\s*['\"]?version['\"]?\s*(?:=>|:)\s*"
    r"(?:\"[^\"\n]*\"|'[^'\n]*'|\(?[\dA-Za-z_.+*~\s,-]*\)?)\s*,?\s*$")


def _names_a_version(name: str) -> bool:
    """Whether a name has ``version`` or ``release`` for one of its words:
    ``VERSION``, ``__version__``, ``kVersion``, ``release_version``."""
    words = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+", name)
    return any(w.lower() in ("version", "release") for w in words)


def _is_version_line(line: str) -> bool:
    m = _ASSIGNED_NAME.match(line)
    if m and _names_a_version(m.group(1)):
        return True
    m = _DEFINED_NAME.match(line)
    if m and _names_a_version(m.group(1)):
        return True
    return _VERSION_ENTRY.match(line) is not None


def version_marker_only(marker_original: str) -> bool:
    """Whether every line of a conflict states a version.

    The conflict's sides are read from the marked text: the lines between a
    ``<<<<<<<`` line and ``=======``, and between that and a ``>>>>>>>``
    line; blank lines are not content. The answer is yes only when there
    is content and every line of it is a version line: a constant, a
    variable or a define under a name that says version or release, given a
    literal. Any other line, in any block, and the conflict stays: a line
    read wrongly as a separator only adds lines to a side, so it can keep a
    case in and cannot put one out.

    Two branches each bumping the version produce this conflict in every
    release merge of a repository. Its resolution is to keep the newer
    number, which says nothing about how sides combine, and in one
    repository 173 of 400 mined merges were that line alone.
    """
    content: list[str] = []
    side = 0  # 0 outside a block, 1 the first side, 2 the second
    for line in marker_original.splitlines():
        if side == 0 and line.startswith("<<<<<<< "):
            side = 1
        elif side == 1 and line == "=======":
            side = 2
        elif side == 2 and line.startswith(">>>>>>> "):
            side = 0
        elif side:
            content.append(line)
    content = [line for line in content if line.strip()]
    return bool(content) and all(_is_version_line(line) for line in content)


def admit_case(
    conflict_path: str,
    base: str,
    current: str,
    replayed: str,
    merged: str,
    marker_original: str | None,
    language: str,
    seen_hashes: set[str],
    merge_driver: str | None = None,
) -> tuple[bool, str | None]:
    """Corpus admission check for one mined conflict tuple (s27 integration).

    Returns ``(admit, reject_reason)``. Rejects, in order:
    - ``non_source``: the real conflict path's extension is outside
      :data:`_SOURCE_EXTS` (binary/localization/generated artifacts).
    - ``merge_driver`` (S30-177): the era's .gitattributes declare an
      auto-resolving driver (``merge=union``/``ours``) for the conflict
      path — the harness's rebase materialization resolves the file BY
      THE PROJECT'S DESIGN and the case can never be presented as a
      conflict (clickhouse's SettingsChangesHistory.cpp; 12 corpus cases).
    - ``binary``: a NUL byte in any of the four texts.
    - ``clean_merge``: ``marker_original`` is None (regenerated markers
      merge cleanly — no conflict to resolve; previously silent).
    - ``empty_markers``: ``marker_original`` is empty (binary merges yield
      "" — slipped the None guard).
    - ``version_marker_only``: every line of the conflict states a version
      (two release branches each bumping it). See :func:`version_marker_only`.
    - ``duplicate``: identical (base, current, replayed, merged) content
      already admitted — adjacent merges of one PR re-mine the same tuple.
    - ``py2_oracle``: a ``.py`` oracle that cannot parse under python3
      (language-era; kept for ``.pyx``/``.pxd`` which cython syntax makes
      unparseable as python).
    - ``dup_definitions``: any of the three texts carries duplicate
      top-level same-signature definitions (the human oracle itself kept
      both sides' identical function — tikv-0024's ``decode_data`` ×2;
      a broken oracle and a spuriously-firing dup-eradication trigger).
    """
    import hashlib as _hl
    fp = Path(conflict_path or "")
    if fp.suffix.lower() not in _SOURCE_EXTS:
        return False, "non_source"
    if merge_driver is not None:
        return False, "merge_driver"
    if any("\x00" in t for t in (base, current, replayed, merged)):
        return False, "binary"
    if marker_original is None:
        return False, "clean_merge"
    if not marker_original.strip():
        return False, "empty_markers"
    if version_marker_only(marker_original):
        return False, "version_marker_only"
    h = _content_hash(base, current, replayed, merged)
    if h in seen_hashes:
        return False, "duplicate"
    if language == "python" and fp.suffix.lower() == ".py" \
            and not _parses_as_py3(merged):
        return False, "py2_oracle"
    if language in ("rust", "c", "cpp"):
        from capybase.orchestrator import \
            _shared_context_duplicate_definitions as _dupdef
        from capybase.conflict_extractor import detect_language as _dl
        lang = _dl(conflict_path)
        for text in (base, current, replayed, merged):
            if _dupdef(text, lang):
                return False, "dup_definitions"
    seen_hashes.add(h)
    return True, None


def process(dataset: Dataset, *, language: str | None = "rust", limit: int | None = None) -> int:
    """Walk the extracted dataset, emit JSON cases for ``language``.

    ``language=None`` emits ALL languages (for surveying). ``limit`` caps the
    case count (a large dataset like hdiff's 4298 Python conflicts would explode
    test parametrization). Always prints a language histogram so we see the full
    distribution even when filtering. Returns the count of JSON cases written.
    """
    root = EXTERNAL / dataset.extract_subdir
    if not root.exists():
        print(f"  [error] {root} not extracted; run --dataset {dataset.id} first")
        return 0
    extractor = EXTRACTORS[dataset.extractor]
    # git-history extractors take a merge_limit kwarg; archive extractors don't.
    kwargs: dict = {}
    if "merge_limit" in inspect.signature(extractor).parameters:
        kwargs["merge_limit"] = dataset.merge_limit

    lang_hist: Counter[str] = Counter()
    filtered: Counter[str] = Counter()
    seen_hashes: set[str] = set()
    cases: list[dict] = []
    n = 0
    failure: list[str] = []

    def _stream():
        # RR42-11's refusals are counted and named as they ARRIVE: the
        # stream is never materialized (hdiff's conflicts-* tree alone is
        # ~630 MB of file text, every tuple held at once). A failed mining
        # leg ends the stream and fails the dataset below.
        try:
            for item in extractor(root, **kwargs):
                if isinstance(item, MiningRefusal):
                    filtered["mining_git_failure"] += 1
                    print(f"  [refused] {item.merge_sha[:12]}:{item.path} — "
                          f"{item.reason[:120]}")
                    continue
                yield item
        except MiningGitError as exc:
            failure.append(str(exc))

    for ct in _stream():
        n += 1
        # The extractor already classified the language (extension → category-dir
        # → content heuristics). Fall back to "unknown" only if it couldn't.
        lang = ct.language or "unknown"
        lang_hist[lang] += 1
        if language is not None and lang != language:
            continue
        # Regenerate authentic markers from A/O/B first (admission needs them).
        try:
            marker_original = build_markers(ct.base, ct.current, ct.replayed)
        except MiningGitError as exc:
            # RR42-13's raise: merge-file failing on text it was just
            # handed is the environment (git, the disk), never this case
            failure.append(f"marker regeneration: {exc}")
            break
        # S30-177: the era's attributes + any auto-resolving merge driver
        # declared for this path (git-history datasets only — archive
        # tuples carry no merge provenance and no attribute context).
        _era_attrs: dict[str, str] = {}
        _driver = None
        if ct.merge_sha:
            _era_attrs = era_attributes(root, ct.merge_sha)
            _driver = merge_driver_for(_era_attrs, ct.conflict_path)
        # Corpus admission (s27): non-source paths, binaries, empty/duplicate
        # tuples, and language-era python oracles never enter the corpus;
        # S30-177 adds the merge-driver class.
        ok, why = admit_case(
            ct.conflict_path, ct.base, ct.current, ct.replayed, ct.merged,
            marker_original, lang, seen_hashes, merge_driver=_driver)
        if not ok:
            filtered[why] += 1
            continue
        if limit is not None and len(cases) >= limit:
            continue  # keep scanning for the histogram, but stop emitting
        # Skip cases where the human merge M still contains conflict markers.
        # This happens when M is a docs file (RST ``=======`` underlines look
        # like markers) or a genuinely unresolved merge — either way it's not a
        # usable oracle.
        from capybase.adapters.parsers import contains_markers as _has_markers
        if _has_markers(ct.merged):
            filtered["markers_in_oracle"] += 1
            continue
        # S30-177's authoritative gate, LAST and only for genuinely-admitted
        # candidates (a ~50-100ms synth per case): the harness's own
        # materialization — attributed rebase, era-correct — must actually
        # leave conflict markers. Rejects the union/ours class the driver
        # check names explicitly, plus could-not-apply/no-markers shapes and
        # text/eol normalization divergences merge-file cannot see.
        if ct.merge_sha and not materializes_as_conflict(
                ct.base, ct.current, ct.replayed, ct.conflict_path,
                _era_attrs):
            filtered["rebase_unmaterializable"] += 1
            continue
        ext = _LANG_EXT.get(lang, "txt")
        idx = len(cases) + 1
        cases.append({
            "id": f"{dataset.id}-{idx:04d}",
            "dataset": dataset.id,
            "path": f"conflict_{idx:04d}.{ext}",
            "language": lang,
            "base": ct.base,
            "current": ct.current,
            "replayed": ct.replayed,
            "expected_resolved": ct.merged,
            "marker_original": marker_original,
            "license": dataset.license,
            "source_url": dataset.source_url,
            # git-history provenance (empty for archive datasets like hdiff).
            # Lets a test check the repo out at M and run the real toolchain.
            "merge_sha": ct.merge_sha,
            "conflict_path": ct.conflict_path,
        })

    if failure:
        # RR42-11: a failed mining leg is a FAILURE, never "no conflicts
        # found" — the run exits nonzero (main names the dataset) so the
        # corpus never silently shrinks behind a broken clone or a dead
        # remote; nothing is written or cleared for this dataset.
        print(f"  [error] mining failed for {dataset.id}: {failure[0]}")
        return -1

    # Histogram report (the key diagnostic: what does this dataset contain?).
    print(f"  [scan] {dataset.id}: {n} conflict tuples")
    print("  [histogram] language distribution:")
    for lang, count in lang_hist.most_common():
        marker = ""
        if language is not None and lang == language:
            marker = f"  <-- selected ({language})"
        print(f"    {lang:12s} {count:6d}{marker}")
    if filtered:
        print("  [filtered] corpus admission rejects:")
        for why, count in filtered.most_common():
            print(f"    {why:24s} {count:6d}")

    # RR46-44: the clear runs on the ZERO-YIELD path too — a successful
    # mine that found nothing means the dataset no longer provides these
    # cases; retaining them was the mirror image of the mine twin's
    # destroy-on-failure (the two miners implemented OPPOSITE staleness
    # laws). Failures never reach here (they raise, RR42-11).
    TESTDATA.mkdir(parents=True, exist_ok=True)
    for old in TESTDATA.glob(f"{dataset.id}-*.json"):
        old.unlink()
    if not cases:
        label = language or "any language"
        print(f"  [result] no {label} conflicts found in {dataset.id}")
        if language is not None and language not in lang_hist:
            print(f"           (this dataset has no {language} content; the registry is")
            print("            ready for the next dataset — add a DATASETS entry)")
        return 0

    # Write JSON cases.
    # RR47-29 (RR46-40's law, the third writer): tmp+rename — one torn
    # case file is a skipped case at every future load
    import os as _os_w
    for case in cases:
        _dst = TESTDATA / f"{case['id']}.json"
        _tmp_w = _dst.with_suffix(".json.tmp")
        _tmp_w.write_text(
            json.dumps(case, indent=2, ensure_ascii=False),
            encoding="utf-8")
        _os_w.replace(_tmp_w, _dst)
    wrote = len(cases)
    capped = f" (capped at {limit})" if limit and lang_hist.get(language, 0) > limit else ""
    label = language or "all-language"
    print(f"  [wrote] {wrote} {label} case(s) to {TESTDATA}{capped}")
    return wrote


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def snapshot_case_ids(out_path: Path) -> int:
    """S30-177: write ``{content_hash: [case_id, ...]}`` for every case
    currently in the corpus. Take this BEFORE a re-mine;
    ``--preserve-ids`` consumes it after, so surviving cases keep their ids
    and removals leave gaps instead of renumbering (sequential ids are
    emission-order — a removal shifts every later id and silently corrupts
    id-keyed trial history). The value is a LIST: the corpus legitimately
    carries cross-dataset content twins (the dedup gate is per-dataset);
    a single-id map would silently drop the earlier-sorted twin's mapping
    on a full re-mine."""
    mapping: dict[str, list[str]] = {}
    for f in sorted(TESTDATA.glob("*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            mapping.setdefault(_content_hash(
                d["base"], d["current"], d["replayed"],
                d["expected_resolved"]), []).append(d["id"])
        except Exception:  # noqa: BLE001 — strays (index.json etc.) skip
            continue
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # RR47-29: atomic (the mine twin's shape)
    import os as _os_s
    _tmp_s = out_path.with_suffix(".json.tmp")
    _tmp_s.write_text(json.dumps(mapping, indent=1), encoding="utf-8")
    _os_s.replace(_tmp_s, out_path)
    print(f"==> snapshot: {sum(len(v) for v in mapping.values())} case id(s)"
          f" -> {out_path}")
    return len(mapping)


def preserve_case_ids(dataset_id: str, snapshot_path: Path,
                      *, allow_new: bool = False) -> int:
    """Remap the just-written ``{dataset_id}-*.json`` cases onto their old
    ids via the content-hash snapshot. Preserved files are renamed (id
    field + filename).

    Default (a gate-TIGHTENING re-mine): a file whose content has no
    snapshot match is REMOVED — the re-mined dataset is exactly the
    snapshot's members minus whatever the new gates rejected (S30-177:
    only the 12 merge=union cases leave; nothing may silently join).
    ``allow_new=True`` (a future corpus-EXPANDING re-mine) instead keeps
    unmatched files, bumping any whose sequential id collides with a
    preserved old id to the next free id (two-pass via temp names, so no
    window exists where two files claim one id). Returns the preserved
    count."""
    try:
        snapshot: dict[str, list[str]] = json.loads(
            snapshot_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"  [preserve-ids] snapshot unreadable ({exc}); ids unchanged")
        return 0
    prefix = f"{dataset_id}-"
    files = sorted(TESTDATA.glob(f"{prefix}*.json"))
    by_hash: dict[str, Path] = {}
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        by_hash[_content_hash(
            d["base"], d["current"], d["replayed"],
            d["expected_resolved"])] = f
    # The old ids this re-mine's survivors claim. The snapshot values are
    # id LISTS (cross-dataset twins share a hash): take the FIRST unused
    # id of THIS dataset's prefix, consuming it so two twins can never
    # claim one id.
    used_snapshot_ids: set[str] = set()
    claims: dict[str, Path] = {}
    for h, f in by_hash.items():
        olds = snapshot.get(h)
        if not isinstance(olds, list):
            continue
        old = next((o for o in olds
                    if o.startswith(prefix) and o not in used_snapshot_ids),
                   None)
        if old is not None:
            used_snapshot_ids.add(old)
            claims[old] = f
    if not allow_new:
        # Prune-to-snapshot: delete every just-written file whose content
        # the snapshot does not carry — the tightening re-mine's exact set.
        # (Fall through: the preserved files still take their old ids.)
        unmatched = [f for h, f in by_hash.items() if h not in snapshot]
        for f in unmatched:
            f.unlink()
        if unmatched or claims:
            print(f"  [preserve-ids] {dataset_id}: pruning "
                  f"{len(unmatched)} unmatched case(s); {len(claims)} "
                  f"preserved")
    files = sorted(TESTDATA.glob(f"{prefix}*.json"))
    claimed_ids = set(claims)
    # Pass 1: move EVERY just-written file to a temp name (free the space).
    temps: list[tuple[Path, dict]] = []
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        tmp = f.with_name(f.name + ".preserving")
        f.rename(tmp)
        temps.append((tmp, d))
    # Pass 2: assign final ids — preserved files take their old id; a new
    # case whose sequential id is claimed takes the next free id.
    used = set(claimed_ids)
    next_free = 1
    preserved = 0
    for tmp, d in temps:
        h = _content_hash(d["base"], d["current"], d["replayed"],
                          d["expected_resolved"])
        olds = snapshot.get(h) if h in snapshot else None
        final_id = (next((o for o in olds
                          if o.startswith(prefix) and o in claimed_ids), None)
                    if isinstance(olds, list) else None)
        if final_id is None:
            while True:
                cand = f"{prefix}{next_free:04d}"
                next_free += 1
                if cand not in used:
                    final_id = cand
                    break
        used.add(final_id)
        d["id"] = final_id
        if final_id in claimed_ids:
            # The synthetic path field is index-derived (conflict_NNNN.ext);
            # restore it to match the PRESERVED id or the file diverges
            # from its pre-re-mine bytes for every renumbered survivor.
            _ext = Path(d.get("path", "")).suffix or ".txt"
            _num = final_id.rsplit("-", 1)[1]
            d["path"] = f"conflict_{int(_num):04d}{_ext}"
        # RR47-29: the final write is atomic too (tmp+rename; the
        # preserve-ids path's own tmp is the READ staging copy)
        import os as _os_p
        _fin = tmp.with_name(f"{final_id}.json")
        _tmp_p = _fin.with_suffix(".json.tmp")
        _tmp_p.write_text(
            json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
        _os_p.replace(_tmp_p, _fin)
        tmp.unlink()
        if final_id in claimed_ids:
            preserved += 1
    print(f"  [preserve-ids] {dataset_id}: {preserved} case(s) kept their "
          f"old id; {len(temps) - preserved} took new ids")
    return preserved


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=(
            "Download open merge-conflict datasets and process them into "
            "usable capybase test cases (Method D real-world harvesting)."
        )
    )
    ap.add_argument(
        "--dataset", choices=list(DATASETS) + ["all"], default="all",
        help="which dataset to fetch+process (default: all)",
    )
    ap.add_argument("--list", action="store_true", help="list the dataset registry and exit")
    ap.add_argument(
        "--language", default="rust",
        choices=["rust", "python", "c", "cpp", "php", "all"],
        help="which language's conflicts to emit (default: rust). Use 'all' to "
             "emit every language (surveying a dataset). RR47-27: choices — "
             "an unmapped value used to silently mine ALL languages (the old "
             "php bug's shape on the unmapped tail).",
    )
    ap.add_argument(
        "--limit", type=int, default=None,
        help="cap the number of cases emitted per dataset (a large dataset would "
             "explode test parametrization). The full histogram still prints.",
    )
    ap.add_argument(
        "--rebase-scenarios", action="store_true",
        help="also mine MULTI-COMMIT rebase scenarios (a source branch of N commits "
             "replayed onto a target, with conflicts at specific steps). These are "
             "what exercise the history-aware mechanisms; delegated to "
             "scripts/mine_rebase_scenarios.py. Single-file mining still runs.",
    )
    ap.add_argument(
        "--max-scenarios", type=int, default=40,
        help="cap rebase scenarios per repo when --rebase-scenarios is set (default 40).",
    )
    ap.add_argument(
        "--snapshot-ids", metavar="PATH",
        help="write {content_hash: case_id} for EVERY case currently in the "
             "corpus and exit — the pre-re-mine snapshot for --preserve-ids.",
    )
    ap.add_argument(
        "--allow-new", action="store_true",
        help="with --preserve-ids: keep cases the snapshot does not carry "
             "(a corpus-EXPANDING re-mine) instead of pruning them (the "
             "gate-tightening default).",
    )
    ap.add_argument(
        "--preserve-ids", metavar="PATH",
        help="after processing, remap each just-written case whose content "
             "hash matches the snapshot (written by --snapshot-ids) back to "
             "its OLD id — removals leave gaps instead of renumbering every "
             "later case (S30-177: sequential ids would silently corrupt "
             "id-keyed trial history).",
    )
    args = ap.parse_args(argv)

    if args.list:
        print("Dataset registry:")
        for ds in DATASETS.values():
            print(f"  {ds.id:20s} {ds.license:10s} {ds.source_url}")
        return 0

    if args.snapshot_ids:
        snapshot_case_ids(Path(args.snapshot_ids))
        return 0

    language = None if args.language == "all" else args.language
    selected = list(DATASETS.values()) if args.dataset == "all" else [DATASETS[args.dataset]]
    total_cases = 0
    failed: list[str] = []
    for ds in selected:
        print(f"==> dataset: {ds.id} ({ds.kind}, {ds.license})")
        fetch(ds)
        wrote = process(ds, language=language, limit=args.limit)
        if wrote < 0:
            # RR42-11: a mining FAILURE is a failed run, never "no
            # conflicts" with a healthy exit.
            failed.append(ds.id)
        else:
            total_cases += wrote
        print()
    if failed:
        print(f"==> mining FAILED for: {', '.join(failed)} "
              f"(cases NOT written for those datasets)")
        return 1
    if args.preserve_ids:
        for ds in selected:
            preserve_case_ids(ds.id, Path(args.preserve_ids),
                              allow_new=args.allow_new)
    print(f"==> done. {total_cases} case(s) written to {TESTDATA}")
    if total_cases == 0:
        print("    (no test data generated)")

    # Multi-commit rebase scenario mining (the history-aware corpus). Delegated to
    # the sibling script so the mining logic lives in one place. Only git-history
    # datasets can yield rebase scenarios (archives have no commit graph).
    if args.rebase_scenarios:
        from scripts.mine_rebase_scenarios import process as mine_process

        print("\n==> mining multi-commit rebase scenarios (--rebase-scenarios)")
        gh = [ds for ds in selected if ds.kind == "git-history"]
        total_scenarios = 0
        for ds in gh:
            print(f"==> scenario mining: {ds.id}")
            total_scenarios += mine_process(
                ds, max_scenarios=args.max_scenarios, language=args.language,
            )
        print(f"==> done. {total_scenarios} scenario(s) written to "
              f"extracted-testdata/rebase-scenarios/")
        if total_scenarios == 0:
            print("    (no scenarios mined; tests/test_rebase_scenarios.py will skip)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
