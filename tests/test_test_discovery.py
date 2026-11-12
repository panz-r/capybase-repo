"""M9 / SA4 (S29-313f, M9-D): relevant existing-test discovery —
tests from S/R/T classified by branch provenance; the selection;
the candidate-presence reporting; the doctrine that the
candidate's test tree alone lies.
"""

from __future__ import annotations

import subprocess

import pytest

from corpus._gitshim import git
from capybase.git_backend import GitBackend
from capybase.test_discovery import (
    TestProvenance,
    discover_tests,
)


def _oid(repo, ref):
    return subprocess.run(["git", "rev-parse", ref], cwd=repo,
                          capture_output=True, text=True,
                          check=True).stdout.strip()


@pytest.fixture
def repo():
    # RR48-33: yield-fixture with teardown — the old mktemp -d shape
    # leaked one repo per test (and carried a dead `r = Path = None`)
    import shutil
    from pathlib import Path as _P
    r = _P(subprocess.run(
        ["mktemp", "-d"], capture_output=True, text=True,
        check=True).stdout.strip())
    try:
        yield from _build_repo(r)
    finally:
        shutil.rmtree(r, ignore_errors=True)


def _build_repo(r):
    git(r, "init", "-q", "-b", "main")
    # S: the shared net + two capturing tests (one R will delete,
    # one T will delete)
    (r / "tests").mkdir()
    (r / "tests" / "test_shared.py").write_text("def t(): pass\n")
    (r / "tests" / "test_r_captures.py").write_text(
        "def t(): assert x == 2\n")
    (r / "tests" / "test_t_captures.py").write_text(
        "def t(): assert y == 3\n")
    (r / "tests" / "test_common.py").write_text(
        "def t(): pass\n")
    (r / "plain_helper.py").write_text("x = 1\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "S")
    s = _oid(r, "HEAD")
    # R: adds its own test, DELETES t's capturing test, changes
    # test_common
    git(r, "checkout", "-q", "-b", "feat")
    (r / "tests" / "test_replay_new.py").write_text(
        "def t(): assert x == 2\n")
    (r / "tests" / "test_t_captures.py").unlink()
    (r / "tests" / "test_common.py").write_text(
        "def t(): assert x == 9\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "R")
    replay = _oid(r, "HEAD")
    # T: adds its own test, DELETES r's capturing test
    git(r, "checkout", "-q", "main")
    (r / "tests" / "test_target_new.py").write_text(
        "def t(): assert y == 3\n")
    (r / "tests" / "test_r_captures.py").unlink()
    git(r, "add", "-A")
    git(r, "commit", "-qm", "T")
    target = _oid(r, "HEAD")
    yield {"repo": r, "git": GitBackend(r), "source": s,
           "replay": replay, "target": target}


def test_the_provenance_table_over_a_real_repo(repo):
    inv = discover_tests(repo["git"],
                         source_oid=repo["source"],
                         replay_oid=repo["replay"],
                         target_oid=repo["target"])
    cls = {p: inv.classification(p) for p in inv.entries}
    # the replayed commit's OWN test — the most direct intent
    assert cls["tests/test_replay_new.py"] is \
        TestProvenance.REPLAY_ADDED
    # the target's post-fork test — what the evolved branch expects
    assert cls["tests/test_target_new.py"] is \
        TestProvenance.TARGET_ADDED
    # the deleted capturing tests — the doctrine's core shape
    assert cls["tests/test_t_captures.py"] is \
        TestProvenance.REPLAY_DELETED
    assert cls["tests/test_r_captures.py"] is \
        TestProvenance.TARGET_DELETED
    # a content change on one branch
    assert cls["tests/test_common.py"] is \
        TestProvenance.REPLAY_CHANGED
    # the untouched net
    assert cls["tests/test_shared.py"] is TestProvenance.SHARED
    # non-test files never enter the inventory
    assert "plain_helper.py" not in inv.entries


def test_the_selection_excludes_the_shared_net(repo):
    inv = discover_tests(repo["git"],
                         source_oid=repo["source"],
                         replay_oid=repo["replay"],
                         target_oid=repo["target"])
    sel = inv.select()
    assert "tests/test_shared.py" not in sel
    assert set(sel) == {
        "tests/test_replay_new.py", "tests/test_target_new.py",
        "tests/test_t_captures.py", "tests/test_r_captures.py",
        "tests/test_common.py"}


def test_the_candidate_tree_alone_lies(repo):
    # the merged candidate keeps R's deletions: discovering from C
    # alone would never see T's deleted capturing test — the
    # inventory reads S/R/T and REPORTS C's presence
    r = repo["repo"]
    git(r, "checkout", "-q", "-b", "cand", "feat")
    cand = _oid(r, "HEAD")
    inv = discover_tests(repo["git"],
                         source_oid=repo["source"],
                         replay_oid=repo["replay"],
                         target_oid=repo["target"],
                         candidate_oid=cand)
    signals = inv.transplant_signals()
    # T's capturing test is interesting AND absent from C — the
    # transplantation signal (SA5's shape)
    assert "tests/test_target_new.py" in signals
    assert "tests/test_t_captures.py" not in signals  # R deleted
    # ...it was deleted by R, so C lacks it too — but it IS in the
    # interesting set (the deletion is the information)
    assert "tests/test_t_captures.py" in inv.select()
    assert inv.candidate_presence["tests/test_t_captures.py"] is \
        False


def test_both_added_and_the_interaction_classes():
    # a same-content add from both branches; a diverged add; and
    # an all-three-differ interaction — constructed via direct
    # classification (the table's edge shapes)
    from capybase.test_discovery import _classify
    assert _classify(None, "h1", None) is \
        TestProvenance.REPLAY_ADDED
    assert _classify(None, None, "h1") is \
        TestProvenance.TARGET_ADDED
    assert _classify(None, "h1", "h1") is \
        TestProvenance.BOTH_ADDED_AGREE
    assert _classify(None, "h1", "h2") is \
        TestProvenance.BOTH_ADDED_DIVERGED
    assert _classify("h1", None, None) is \
        TestProvenance.BOTH_DELETED
    assert _classify("h1", "h2", "h3") is \
        TestProvenance.TEST_INTERACTION


def test_a_bogus_candidate_oid_reports_empty_presence(repo):
    inv = discover_tests(repo["git"],
                         source_oid=repo["source"],
                         replay_oid=repo["replay"],
                         target_oid=repo["target"],
                         candidate_oid="0" * 40)
    assert inv.entries                      # S/R/T still discovered
    # RR48-29: `== {}`, not `not any(...)` — the file's own docstring
    # names the all-False NON-EMPTY dict "the lie", and not-any passes
    # under that exact shape (the RR34-31 law is `== {}`)
    assert inv.candidate_presence == {}


def test_an_unreadable_version_raises(tmp_path):
    from capybase.git_backend import GitBackend
    r = tmp_path            # RR48-33: pytest-managed, not a leaked mkdtemp
    git(r, "init", "-q", "-b", "main")
    (r / "tests").mkdir()
    (r / "tests" / "test_a.py").write_text("x\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "s")
    with pytest.raises(ValueError, match="did not read"):
        discover_tests(GitBackend(r), source_oid="0" * 40,
                       replay_oid=_oid(r, "HEAD"),
                       target_oid=_oid(r, "HEAD"))


def test_the_to_dict_serialization_shape(repo):
    """RR48-33: renamed — production has `to_dict` ONLY (no from_dict),
    so this is one-way serialization, not a round trip."""
    inv = discover_tests(repo["git"],
                         source_oid=repo["source"],
                         replay_oid=repo["replay"],
                         target_oid=repo["target"])
    d = inv.to_dict()
    assert [e["path"] for e in d["entries"]] == sorted(
        inv.entries)
    entry = next(e for e in d["entries"]
                 if e["path"] == "tests/test_replay_new.py")
    assert entry["provenance"] == "replay_added"
    assert entry["source_sha"] is None


def test_rr_n56_l0_probes_only_executable_test_scripts():
    """RR-N-56: the L0 semantic-assurance probe runs files DIRECTLY
    (_sys.executable, p) — the old bare _is_test_path inventory let
    any tests/ asset through: a tests/fixtures/sample.json selected
    alphabetically before the real scripts burned the whole 2-probe
    budget on SyntaxErrors across all four version runs. The
    executability predicate admits only .py test scripts, excluding
    the package marker and the pytest fixture-definition module
    (their bodies execute nothing useful — a wasted probe slot)."""
    from capybase.test_discovery import is_executable_test_script
    # non-Python assets and support files: NEVER executable probes
    for p in ("tests/fixtures/sample.json", "tests/data/input.csv",
              "tests/Makefile", "tests/CMakeLists.txt",
              "tests/test.c", "tests/test_config.yaml",
              "tests/__init__.py", "tests/conftest.py"):
        assert is_executable_test_script(p) is False, p
    # real test scripts: executable
    for p in ("tests/test_sample.py", "src/widget_test.py",
              "tests/helpers.py"):
        assert is_executable_test_script(p) is True, p


def test_rr_n56_shared_test_path_predicate_stays_broad():
    """The CONTROL: the shared path-shape predicate is DELIBERATELY
    broad — cluster_repair's test-edit veto (a repair touching
    tests/data.json never counts as a repair) and structural's
    COMMIT_TEST_ONLY classification (test-infra assets count) WANT
    tests/ assets to match. The RR-N-56 fix narrowed only the L0
    probe's filter, never the classification guards."""
    from capybase.test_discovery import _is_test_path
    assert _is_test_path("tests/Makefile") is True
    assert _is_test_path("tests/data.json") is True
    assert _is_test_path("tests/fixtures/sample.json") is True


def test_rr14_22_polyglot_test_suffixes_discovered():
    """RR14-22 (fails pre-fix): _is_test_path hardcoded the PYTHON
    suffixes — Go's convention (_test.go, in-package beside the
    source, never under tests/) meant discover_tests found ZERO tests
    across every Go rebase (no provenance, no semantic assurance).
    The full _test suffix family matches; the executable-probe
    sibling keeps its .py-only RUNNABILITY law."""
    from capybase.test_discovery import _is_test_path
    from capybase.test_discovery import is_executable_test_script
    for p in ("pkg/api/client_test.go", "a_test.rs", "a_test.cpp",
              "a_test.cc", "a_test.c", "a_test.ts", "a_test.js",
              "x_test.py"):
        assert _is_test_path(p), p
    # controls: source files stay out; the old shapes still match
    assert not _is_test_path("src/main.rs")
    assert not _is_test_path("pkg/api/client.go")
    assert _is_test_path("test_x.py") and _is_test_path("tests/a.py")
    # the executable probe remains .py-only (the RR-N-56 runnability law)
    assert not is_executable_test_script("client_test.go")


def test_rf13_jest_dot_conventions_discovered():
    """RF-13 residual: the jest/vitest DOT conventions (foo.spec.ts,
    foo.test.js) — the deliberately-broad path doctrine admits them;
    transplant reuses this one predicate, so discovery and
    transplantation stay in lockstep (the RF's divergence claim was
    probed and found already unified)."""
    from capybase.test_discovery import _is_test_path
    for p in ("foo.spec.ts", "foo.test.ts", "foo.test.js",
              "foo.spec.jsx", "foo.test.jsx"):
        assert _is_test_path(p), p
    # a source file named like the convention's TAIL still stays out
    assert not _is_test_path("src/main.ts")
    assert not _is_test_path("pkg/spec.ts".replace("spec.ts", "types.ts"))


def test_rr16_37_no_candidate_means_absence_unknown_not_absent(tmp_path):
    """RR16-37: discover_tests without candidate_oid populated
    candidate_presence with ALL-FALSE entries — transplant_signals
    read every False as known-absence and fabricated a
    transplantation obligation for every interesting test in the
    repository (probe pre-fix: a target-added test signaled without
    any candidate tree existing). The blueprint's empty-dict guard
    alone could not fire — the dict was NON-empty (all False); the
    population side is the other half: presence is recorded only
    when a candidate was CONSULTED, and empty means unknown."""
    import subprocess
    from capybase.git_backend import GitBackend
    from capybase.test_discovery import discover_tests

    r = tmp_path / "r"
    r.mkdir()
    for cmd in (["git", "init", "-q", "-b", "main"],
                ["git", "config", "user.email", "t@t"],
                ["git", "config", "user.name", "t"]):
        subprocess.run(cmd, cwd=r, check=True)
    (r / "tests").mkdir()
    (r / "tests/test_a.py").write_text("A = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=r, check=True)
    gb = GitBackend(r)
    src = gb.head_oid()
    (r / "tests/test_b.py").write_text("B = 1\n")
    subprocess.run(["git", "add", "-A"], cwd=r, check=True)
    subprocess.run(["git", "commit", "-qm", "target adds b"],
                   cwd=r, check=True)
    tgt = gb.head_oid()

    # the victim: no candidate consulted -> no signals (pre-fix:
    # ['tests/test_b.py'], a fictitious obligation)
    inv = discover_tests(gb, source_oid=src, replay_oid=src,
                         target_oid=tgt)
    assert inv.candidate_presence == {}
    assert inv.transplant_signals() == []

    # the genuine shape survives: candidate CONSULTED and missing b
    inv2 = discover_tests(gb, source_oid=src, replay_oid=src,
                          target_oid=tgt, candidate_oid=src)
    assert inv2.candidate_presence == {
        "tests/test_a.py": True, "tests/test_b.py": False}
    assert inv2.transplant_signals() == ["tests/test_b.py"]

    # candidate consulted and carrying b: known-present, no signal
    inv3 = discover_tests(gb, source_oid=src, replay_oid=src,
                          target_oid=tgt, candidate_oid=tgt)
    assert inv3.transplant_signals() == []


def test_rr18_32_contested_target_deletion_transplants(repo):
    """RR18-32 (fails pre-fix): T deleted the test file AND R
    modified the test — a modify/delete CONFLICT. The old filter
    suppressed every TARGET_DELETED unconditionally, so the
    replayed branch's modified capturing test (the doctrine's own
    named shape: 'the replayed commit's own capturing test,
    deleted by the target') never reached SA5's transplantation —
    probe pre-fix through the real discover_tests:
    transplant_signals() == [] with the token-expiry test gone."""
    import subprocess
    from pathlib import Path
    r = repo["repo"]
    # R modifies test_r_captures.py (its capturing test), T deletes it
    git(r, "checkout", "-q", "feat")
    (r / "tests/test_r_captures.py").write_text(
        "def t(): assert x == 42\n")
    git(r, "add", "-A")
    git(r, "commit", "-qm", "R modifies its capturing test")
    replay2 = _oid(r, "HEAD")
    # candidate: merged onto T's tree — the file is absent (T won
    # the file-level merge)
    inv = discover_tests(
        repo["git"], source_oid=repo["source"], replay_oid=replay2,
        target_oid=repo["target"], candidate_oid=repo["target"])
    assert inv.classification("tests/test_r_captures.py") is \
        TestProvenance.TARGET_DELETED  # classification unchanged
    # the CONTESTED deletion signals; the CLEAN deletions stay
    # suppressed (R deleted test_t_captures — its own intent)
    signals = inv.transplant_signals()
    assert "tests/test_r_captures.py" in signals
    assert "tests/test_t_captures.py" not in signals


def test_rr18_32_clean_target_deletion_stays_suppressed(repo):
    """The control: T deletes a test R never touched (r == s) — a
    CLEAN deliberate deletion; no transplant signal fires (the
    existing fixture shape, now pinned at the signal level)."""
    inv = discover_tests(
        repo["git"], source_oid=repo["source"],
        replay_oid=repo["replay"], target_oid=repo["target"],
        candidate_oid=repo["target"])
    assert "tests/test_r_captures.py" not in inv.transplant_signals()


def test_rr20_31_quoted_tree_paths_stay_raw(tmp_path):
    """RR20-31 (fails pre-fix: git C-quotes tree paths carrying
    tabs/quotes/non-ASCII, and the quoted key failed the _test suffix
    checks AND could not be fed back to git for the blob read): -z
    emits NUL-separated RAW paths — the quoting never happens (the
    RR19-60 law). NOTE the calibration: plain SPACES do not trigger
    ls-tree quoting on git 2.53 (live-probed) — the report's
    space-path example is unquoted by git itself; the quoted class is
    tab/quote/non-ASCII, which this fixture carries."""
    import subprocess
    from pathlib import Path
    from capybase.git_backend import GitBackend
    from capybase.test_discovery import _is_test_path, _ls_tree_blobs

    repo = tmp_path / "r"
    repo.mkdir()

    def g(*a):
        subprocess.run(["git", "-C", str(repo), *a], check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t"); g("config", "user.name", "t")
    (repo / "pkg").mkdir()
    quoted = 'pkg/weird"name_test.py'          # a quote forces quoting
    (repo / quoted).write_text("def test_q():\n    pass\n")
    (repo / "pkg/normal_test.py").write_text("def test_n():\n    pass\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q", "-m", "c")
    head = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                          capture_output=True, text=True,
                          check=True).stdout.strip()
    # without -z, git quotes the path — the fixture's premise
    plain = subprocess.run(["git", "-C", str(repo), "ls-tree", "-r", head],
                           capture_output=True, text=True,
                           check=True).stdout
    assert '"' in plain                      # git really quoted it
    blobs = _ls_tree_blobs(GitBackend(repo), head)
    assert quoted in blobs                    # pre-fix: the quoted key
    assert _is_test_path(quoted)              # suffix check passes raw
    # and the raw path resolves the blob through git
    sha = blobs[quoted]
    out = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "-t", sha],
        capture_output=True, text=True, check=True).stdout.strip()
    assert out == "blob"


def test_rr20_58_modify_delete_stays_the_deletion_doctrine():
    """RR20-58 DISPOSITIONED — PINNED DOCTRINE (freeze marker): the
    report wants (s present, r deleted, t modified) reclassified from
    REPLAY_DELETED to TEST_INTERACTION (modify/delete conflict). The
    module's own docstring legislates the current law verbatim ('a
    test a branch DELETED is that branch's provenance regardless of
    the other side's content — the deletion is the information; the
    surviving side's copy is exactly what the candidate's tree alone
    would show, and it LIES'), and the capturing-test fixture pins
    the exact shape (test_t_captures: T-captured, R-deleted ->
    REPLAY_DELETED). The doctrine exists so deliberate deletions
    never resurface as transplant candidates. This marker freezes
    the modify/delete legs of that table."""
    from capybase.test_discovery import TestProvenance, _classify

    assert _classify("sha_s", None, "sha_t_differs") \
        is TestProvenance.REPLAY_DELETED    # modify/delete, R deleted
    assert _classify("sha_s", "sha_r_differs", None) \
        is TestProvenance.TARGET_DELETED    # modify/delete, T deleted
    assert _classify("sha_s", None, "sha_s") \
        is TestProvenance.REPLAY_DELETED    # clean deletion


def test_rr21_25_candidate_leg_reads_verbatim_paths(tmp_path):
    """RR21-25 (fails pre-fix; triggers CALIBRATED by live probe):
    the candidate-presence leg ran an inline newline-split
    `ls-tree -r` without -z — git C-quotes paths carrying
    BACKSLASHES or NON-ASCII ("tests/uni-\\303\\251.py"), the quoted
    key never matched the canonical -z-discovered path, and a
    PRESENT test read as missing (a false transplant obligation).
    (Spaces alone are NOT quoted by ls-tree — the report's premise;
    the real triggers are backslash and non-ASCII, probed.) The
    candidate leg now rides the same -z law as S/R/T (RR20-31),
    keeping the documented bogus-oid tolerance (empty presence)."""
    import subprocess as sp
    from capybase.git_backend import GitBackend
    from capybase.test_discovery import discover_tests
    repo = tmp_path / "r"
    repo.mkdir()
    def g(*a):
        r = sp.run(["git", "-C", str(repo), *a],
                   capture_output=True, text=True)
        assert r.returncode == 0, (a, r.stderr)
        return r
    g("init", "-q", "-b", "main")
    (repo / "tests").mkdir()
    (repo / "tests" / "uni-é.py").write_text("def test_u(): pass\n")
    (repo / "tests" / "back\\slash.py").write_text("def test_b(): pass\n")
    (repo / "tests" / "plain.py").write_text("def test_p(): pass\n")
    g("add", "-A")
    g("-c", "user.email=t@t", "-c", "user.name=t", "commit", "-qm", "c1")
    git = GitBackend(repo)
    inv = discover_tests(git, source_oid="HEAD", replay_oid="HEAD",
                         target_oid="HEAD", candidate_oid="HEAD")
    assert inv.candidate_presence == {
        "tests/back\\slash.py": True,
        "tests/plain.py": True,
        "tests/uni-é.py": True,
    }
    # the documented tolerance: a bogus candidate oid reports empty
    # presence, never raises. MOVED-LAW PIN (RR34-31): the old
    # assertion enshrined the all-False NON-EMPTY lie — the swallow
    # left candidate_oid truthy, RR16-37's empty guard PASSED on
    # the non-empty dict, and transplant obligations were fabricated
    # from a swallowed infrastructure error; unknown is not absent.
    inv2 = discover_tests(git, source_oid="HEAD", replay_oid="HEAD",
                          target_oid="HEAD", candidate_oid="deadbeef")
    assert inv2.candidate_presence == {}
    assert inv2.transplant_signals() == []


def test_rr23_32_directory_matching_is_exact_components():
    """RR23-32 (fails pre-fix): _is_test_path matched '"tests/" in
    path' as a BARE SUBSTRING — tools/speedtests/setup.py read as a
    test path (its repair then cleared the test-edit veto) — and
    the canonical singular test/ convention matched NOTHING
    (test/unit/runner.py → False: zero tests discovered for repos
    following it). The directory test is now EXACT path components:
    a 'test' or 'tests' directory anywhere in the path, nothing
    substring-shaped."""
    from capybase.test_discovery import _is_test_path
    # the singular convention now discovers (pre-fix: all False)
    for p in ("test/unit/runner.py", "test/helpers.py",
              "test/integration/suite.rb", "test/foo.go"):
        assert _is_test_path(p) is True, p
    # substring directories are NOT test dirs (pre-fix: True)
    for p in ("tools/speedtests/setup.py", "speedtests/bench.py",
              "apitests/helper.py", "fixtures/stress_tests_data/"
              "payload.py", "src/entest/x.py"):
        assert _is_test_path(p) is False, p
    # controls: the plural convention, nested, name-shaped, and
    # non-test paths unchanged
    for p in ("tests/test_a.py", "src/tests/x.py", "a_test.go",
              "test_x.py", "foo.spec.ts"):
        assert _is_test_path(p) is True, p
    for p in ("src/main.py", "conftest.py", "testing/run.py",
              "test"):
        assert _is_test_path(p) is False, p
