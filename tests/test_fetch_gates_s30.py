"""S30-177 — gitattribute-aware extraction.

The miner's merge-file runs attribute-blind in a bare temp dir while the
harness materializes via a real rebase inside the era's tree: a project's
own merge=union/ours policy resolves the file BY DESIGN and the case can
never be presented (clickhouse's SettingsChangesHistory.cpp — 12 corpus
cases, three trial SAFE_SKIPs). These pin the two extraction gates and the
ID-preserving regeneration.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "_fetch_gates",
    Path(__file__).resolve().parent.parent
    / "scripts" / "fetch_mergeconflict_datasets.py")
fetch_mod = importlib.util.module_from_spec(_spec)
sys.modules["_fetch_gates"] = fetch_mod
_spec.loader.exec_module(fetch_mod)


# ---------------------------------------------------------------------------
# merge_driver_for — the pure era-attribute matcher
# ---------------------------------------------------------------------------


def test_merge_driver_matches_union_only_from_root_attributes():
    # "ours" is deliberately NOT auto-resolving: on git 2.53 it does not
    # auto-resolve a cherry-pick/rebase (verified empirically) — the
    # reproduction gate, not the cheap matcher, owns that class.
    attrs = {".gitattributes":
             "src/Changelog.cpp merge=union\nsrc/Legacy.cpp merge=ours\n"}
    assert fetch_mod.merge_driver_for(attrs, "src/Changelog.cpp") == "union"
    assert fetch_mod.merge_driver_for(attrs, "src/Legacy.cpp") is None
    assert fetch_mod.merge_driver_for(attrs, "src/Other.cpp") is None


def test_merge_driver_matches_subdirectory_attributes_by_relative_pattern():
    attrs = {"src/.gitattributes": "Core/*.cpp merge=union\n"}
    assert fetch_mod.merge_driver_for(attrs, "src/Core/Foo.cpp") == "union"
    # A file outside the .gitattributes' directory never matches it.
    assert fetch_mod.merge_driver_for(attrs, "Core/Foo.cpp") is None


def test_merge_driver_ignores_custom_drivers_comments_and_non_merge_lines():
    attrs = {".gitattributes":
             "# *.cpp merge=union (commented)\n"
             "*.cpp merge=my_custom_driver\n"
             "*.cpp text=auto\n"}
    assert fetch_mod.merge_driver_for(attrs, "a.cpp") is None


# ---------------------------------------------------------------------------
# era_attributes — era-correctness (the tree AT the merge, not HEAD)
# ---------------------------------------------------------------------------


def _mini_repo(tmp_path):
    import subprocess as sp
    r = tmp_path / "repo"
    r.mkdir()
    def g(*a):
        sp.run(["git", "-C", str(r), *a], check=True, capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t")
    g("config", "user.name", "t")
    (r / "f.txt").write_text("x\n")
    g("add", "-A"); g("commit", "-qm", "before")
    before = sp.run(["git", "-C", str(r), "rev-parse", "HEAD"],
                    capture_output=True, text=True).stdout.strip()
    (r / ".gitattributes").write_text("src/A.cpp merge=union\n")
    g("add", "-A"); g("commit", "-qm", "attrs")
    after = sp.run(["git", "-C", str(r), "rev-parse", "HEAD"],
                   capture_output=True, text=True).stdout.strip()
    return r, before, after


def test_era_attributes_read_the_tree_at_the_merge_sha(tmp_path):
    r, before, after = _mini_repo(tmp_path)
    assert fetch_mod.era_attributes(r, before) == {}  # pre-attribute era
    attrs = fetch_mod.era_attributes(r, after)
    assert "src/A.cpp merge=union" in attrs[".gitattributes"]
    fetch_mod._ERA_ATTRS_CACHE.clear()


# ---------------------------------------------------------------------------
# materializes_as_conflict — the authoritative reproduction gate
# ---------------------------------------------------------------------------


def _changelog_sides():
    # Both sides append different entries at the same spot: merge-file
    # conflicts; the union driver concatenates — clean by design.
    return ("a\nb\n", "a\nb\nc\n", "a\nb\nd\n")


def test_union_driver_materializes_clean_so_the_gate_rejects():
    base, cur, rep = _changelog_sides()
    attrs = {".gitattributes": "log.cpp merge=union\n"}
    assert fetch_mod.materializes_as_conflict(
        base, cur, rep, "log.cpp", attrs) is False


def test_ours_driver_still_conflicts_so_the_case_is_admitted():
    # Empirical (git 2.53): merge=ours does not auto-resolve a rebase —
    # the case IS presentable and must be admitted.
    base, cur, rep = _changelog_sides()
    attrs = {".gitattributes": "log.cpp merge=ours\n"}
    assert fetch_mod.materializes_as_conflict(
        base, cur, rep, "log.cpp", attrs) is True


def test_plain_conflict_materializes_with_markers(capsys):
    # capsys guards the fail-open path: an infra failure inside the synth
    # also returns True — the assertion alone cannot tell them apart.
    base, cur, rep = _changelog_sides()
    assert fetch_mod.materializes_as_conflict(
        base, cur, rep, "log.cpp", {}) is True
    assert "synth infra failure" not in capsys.readouterr().out


def test_custom_driver_is_inert_so_the_case_is_admitted(capsys):
    # An undefined custom driver falls back to the normal text merge under
    # the harness's hermetic env — the conflict must still materialize.
    base, cur, rep = _changelog_sides()
    attrs = {".gitattributes": "log.cpp merge=fancy_lfs_driver\n"}
    assert fetch_mod.materializes_as_conflict(
        base, cur, rep, "log.cpp", attrs) is True
    assert "synth infra failure" not in capsys.readouterr().out


# ---------------------------------------------------------------------------
# admit_case — the new reject reason, in precedence
# ---------------------------------------------------------------------------


def test_admit_case_rejects_merge_driver_after_non_source():
    seen = set()
    # The cheap path gate still runs first.
    ok, why = fetch_mod.admit_case(
        "artifacts/x.mo", "a", "b", "c", "m", "<<<<<<<\n", "python",
        seen, merge_driver="union")
    assert (ok, why) == (False, "non_source")
    # Then the driver gate.
    ok, why = fetch_mod.admit_case(
        "src/log.cpp", "a", "b", "c", "m", "<<<<<<<\n", "cpp",
        set(), merge_driver="union")
    assert (ok, why) == (False, "merge_driver")
    # Legacy behavior untouched when no driver is passed.
    ok, why = fetch_mod.admit_case(
        "src/log.cpp", "a{", "b", "c", "m", "<<<<<<<\n", "cpp", set())
    assert ok is True


# ---------------------------------------------------------------------------
# --snapshot-ids / --preserve-ids — ID-preserving regeneration
# ---------------------------------------------------------------------------


def _write_case(dirpath, cid, base):
    (dirpath / f"{cid}.json").write_text(json.dumps({
        "id": cid, "dataset": cid.rsplit("-", 1)[0], "path": "p",
        "language": "cpp", "base": base, "current": "cur", "replayed": "rep",
        "expected_resolved": "merged", "marker_original": "<<<<",
        "license": "mit", "source_url": "x",
        "merge_sha": "abc", "conflict_path": "src/a.cpp",
    }, indent=2), encoding="utf-8")


def test_snapshot_and_preserve_keep_ids_and_leave_gaps(tmp_path, monkeypatch):
    monkeypatch.setattr(fetch_mod, "TESTDATA", tmp_path)
    _write_case(tmp_path, "ds-history-0001", "one")
    _write_case(tmp_path, "ds-history-0002", "two")
    _write_case(tmp_path, "ds-history-0003", "three")
    snap = tmp_path / "snap.json"
    assert fetch_mod.snapshot_case_ids(snap) == 3

    # Simulate a re-mine: the middle case is EXTRACTED OUT (the union class)
    # and the miner rewrites the dataset sequentially — survivor "three" now
    # sits at 0002, which would renumber it and corrupt id-keyed history.
    (tmp_path / "ds-history-0001.json").unlink()
    (tmp_path / "ds-history-0002.json").unlink()
    (tmp_path / "ds-history-0003.json").unlink()
    _write_case(tmp_path, "ds-history-0001", "one")
    _write_case(tmp_path, "ds-history-0002", "three")

    preserved = fetch_mod.preserve_case_ids("ds-history", snap)
    assert preserved == 2
    ids = sorted(p.stem for p in tmp_path.glob("ds-history-*.json"))
    # Survivors keep their OLD ids; the removal leaves a GAP at 0002
    # (where "two" used to live) — no renumbering, ever.
    assert ids == ["ds-history-0001", "ds-history-0003"]
    got_three = json.loads(
        (tmp_path / "ds-history-0003.json").read_text())
    assert got_three["base"] == "three"  # content, not position, decides


def test_preserve_prunes_unmatched_by_default(tmp_path, monkeypatch):
    # The gate-TIGHTENING default: a case the snapshot does not carry is
    # REMOVED — only the snapshot's members minus the gates' rejects remain.
    monkeypatch.setattr(fetch_mod, "TESTDATA", tmp_path)
    _write_case(tmp_path, "ds-history-0001", "one")
    snap = tmp_path / "snap.json"
    fetch_mod.snapshot_case_ids(snap)
    (tmp_path / "ds-history-0001.json").unlink()
    _write_case(tmp_path, "ds-history-0001", "brand_new")
    _write_case(tmp_path, "ds-history-0002", "one")
    preserved = fetch_mod.preserve_case_ids("ds-history", snap)
    assert preserved == 1
    by_base = {json.loads(p.read_text())["base"]: p.stem
               for p in tmp_path.glob("ds-history-*.json")}
    assert by_base["one"] == "ds-history-0001"   # the survivor keeps its id
    assert "brand_new" not in by_base            # the newcomer is pruned


def test_preserve_allow_new_bumps_a_new_case_off_a_claimed_id(
        tmp_path, monkeypatch):
    # The corpus-EXPANDING mode: a genuinely new case SURVIVES and takes
    # the next free id when the survivor claims its sequential one.
    monkeypatch.setattr(fetch_mod, "TESTDATA", tmp_path)
    _write_case(tmp_path, "ds-history-0001", "one")
    snap = tmp_path / "snap.json"
    fetch_mod.snapshot_case_ids(snap)
    (tmp_path / "ds-history-0001.json").unlink()
    _write_case(tmp_path, "ds-history-0001", "brand_new")
    _write_case(tmp_path, "ds-history-0002", "one")
    fetch_mod.preserve_case_ids("ds-history", snap, allow_new=True)
    by_base = {json.loads(p.read_text())["base"]: p.stem
               for p in tmp_path.glob("ds-history-*.json")}
    assert by_base["one"] == "ds-history-0001"       # the survivor keeps it
    assert by_base["brand_new"] == "ds-history-0002"  # the newcomer bumps
