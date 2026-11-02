"""RR25-01's pins — the correspondence module's four legs, driven
through _classify directly AND through build_correspondence on real
repos."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from capybase.correspondence import (
    NodeRef, _by_fingerprint, _classify, build_correspondence,
)


def test_rr25_01_legs_2_3_4_through_classify():
    """RR25-01 (fails pre-fix): (2) the both-None DELETED return sat
    BEFORE the fingerprint pairing — a dual-side rename never
    consulted the fingerprints; (3-leg part) the paired NodeRef
    carried kind=''/signature='' (the candidate's fields were
    unpacked and discarded); (4) the ambiguity tuple was collected
    and never read — the documented AMBIGUOUS relation was dead
    taxonomy."""
    b_e = {"old_fn": [("a.py", "old_fn", "function", "fp123",
                       "def old_fn(x)")]}
    t_e = {"new_fn": [("a.py", "new_fn", "function", "fp123",
                       "def new_fn(x)")]}

    # leg 2: dual-side rename pairs on BOTH sides
    s_e2 = {"new_fn": [("a.py", "new_fn", "function", "fp123",
                        "def new_fn(x)")]}
    r = _classify("old_fn", b_e["old_fn"], None, None,
                  _by_fingerprint(t_e), _by_fingerprint(s_e2))
    assert r.relation == "RENAMED"
    assert r.current is not None and r.replayed is not None
    assert r.current.name == "new_fn"

    # leg 3-part: the paired NodeRef keeps kind and signature
    s_e = {"old_fn": [("a.py", "old_fn", "function", "fp123",
                       "def old_fn(x)")]}
    r2 = _classify("old_fn", b_e["old_fn"], t_e.get("old_fn"),
                   s_e["old_fn"],
                   _by_fingerprint(t_e), _by_fingerprint(s_e))
    assert r2.relation == "MIXED(RENAMED|UNCHANGED)"
    assert r2.current.kind == "function"
    assert r2.current.signature == "def new_fn(x)"

    # leg 4: multi-match fingerprints surface as AMBIGUOUS
    t_amb = {"fn1": [("a.py", "fn1", "function", "fp123", "x")],
             "fn2": [("b.py", "fn2", "function", "fp123", "y")]}
    r3 = _classify("old_fn", b_e["old_fn"], None, s_e["old_fn"],
                   _by_fingerprint(t_amb), _by_fingerprint(s_e))
    assert r3.relation == "AMBIGUOUS"
    assert any("fingerprint matches" in a for a in r3.ambiguity)

    # leg 1: namesakes across files resolve path-aligned + flagged
    b_ns = {"helper": [("a.py", "helper", "function", "fpa", "s1")]}
    t_ns = {"helper": [("a.py", "helper", "function", "fpa", "s1"),
                       ("z.py", "helper", "function", "fpz", "s2")]}
    r4 = _classify("helper", b_ns["helper"], t_ns["helper"], None,
                   _by_fingerprint(t_ns), {})
    assert r4.current.path == "a.py"          # the continuation
    assert r4.relation == "AMBIGUOUS"         # the namesake flagged
    assert any("namesakes" in a for a in r4.ambiguity)


def _repo(tmp_path: Path):
    repo = tmp_path / "r"
    repo.mkdir()

    def git(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True)
    git("init", "-q", "-b", "main")
    return repo, git


def test_rr25_01_leg1_no_cross_file_overwrite(tmp_path):
    """RR25-01 leg 1 (fails pre-fix): the dict.update merge kept
    only the alphabetically-LAST file's entity per bare name — a
    helper defined in a.py (base, unchanged on target) was silently
    replaced by z.py's unrelated helper in the target index."""
    repo, git = _repo(tmp_path)
    (repo / "a.py").write_text("def helper():\n    return 1\n")
    (repo / "z.py").write_text("x = 0\n")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "base")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    # target modifies z.py, adding an UNRELATED same-named helper;
    # source touches a.py (so the changed-file UNION parses it)
    (repo / "z.py").write_text(
        "def helper():\n    return 99\n")
    git("checkout", "-q", "-b", "src")
    (repo / "a.py").write_text("# note\ndef helper():\n    return 1\n")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "sides")
    tgt = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    recs = build_correspondence(repo, base, tgt, tgt, "python")
    # a.py's helper: present in base AND target (the file never
    # changed) — its record must survive with a real relation, not
    # be overwritten by z.py's helper
    helpers = [r for r in recs
               if r.base and r.base.name == "helper"]
    assert helpers, [(r.base, r.relation) for r in recs]
    a_rec = next(r for r in helpers if r.base.path == "a.py")
    assert a_rec.current is not None
    assert a_rec.current.path == "a.py"   # path-aligned continuation
    # the two namesakes surface as AMBIGUOUS, never silently dropped
    assert a_rec.relation == "AMBIGUOUS"


def test_rr25_01_phantom_added_twins_are_dropped(tmp_path):
    """RR25-01 (fails pre-fix): a rename's NEW name walked the name
    loop too and emitted a second, contradictory ADDED record for
    the entity another record just paired as RENAMED."""
    repo, git = _repo(tmp_path)
    (repo / "a.py").write_text("def old_fn():\n    return 1\n")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "base")
    base = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True).stdout.strip()
    (repo / "a.py").write_text("def new_fn():\n    return 1\n")
    git("add", ".")
    git("-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "rename")
    tgt = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                         capture_output=True, text=True).stdout.strip()
    # BOTH sides renamed (source == target) -> the pure RENAMED
    recs = build_correspondence(repo, base, tgt, tgt, "python")
    assert [r.relation for r in recs] == ["RENAMED"]
    # and no phantom ADDED twin for new_fn anywhere
    assert all(r.base is not None for r in recs)
