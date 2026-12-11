"""M9 / SA4 (S29-313f, M9-D): RELEVANT EXISTING-TEST DISCOVERY —
which tests exist in S, R, and T, classified by branch
provenance, so the semantic ladder runs tests SELECTIVELY.

THE DOCTRINE (the registration's, verbatim in spirit): discover
from S/R/T — never from the candidate's test tree alone. One
branch deleting the other's capturing test is exactly why the
current candidate's test tree alone lies: a test absent from C
may be the most important test there is (the replayed commit's
own capturing test, deleted by the target — running the
candidate's tree would never find it; SA5's transplantation
exists for exactly that shape).

THE PROVENANCE CLASSES (per test path, from the three trees'
blob hashes — the blob oid IS the content hash):
  REPLAY_ADDED    — in R, not in S (the most direct replay-intent
                    evidence)
  TARGET_ADDED    — in T, not in S (what the evolved branch
                    expects)
  BOTH_ADDED      — in R and T, not in S (agreeing = strongest
                    evidence; diverged = a semantic interaction in
                    the test tree itself)
  REPLAY_DELETED  — in S and T, gone from R
  TARGET_DELETED  — in S and R, gone from T
  BOTH_DELETED    — in S only (both branches dropped it)
  REPLAY_CHANGED  — in S and R with different content, T == S
  TARGET_CHANGED  — in S and T with different content, R == S
  TEST_INTERACTION— all three differ (or both changed it
                    differently) — record, never guess
  SHARED          — identical content in every version that has
                    it (the regression net, not the interesting
                    set)

THE SELECTION: anything not SHARED is the interesting set —
the tests whose existence or content a branch changed. The
candidate's presence (when given) rides as REPORTING (a
deleted-away-from-C test is the transplantation signal), never
as a discovery source.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import PurePosixPath

from capybase.git_backend import GitBackend


class TestProvenance(Enum):
    """The provenance classes (the registration's emphasis,
    enumerated)."""

    REPLAY_ADDED = "replay_added"
    TARGET_ADDED = "target_added"
    BOTH_ADDED_AGREE = "both_added_agree"
    BOTH_ADDED_DIVERGED = "both_added_diverged"
    REPLAY_DELETED = "replay_deleted"
    TARGET_DELETED = "target_deleted"
    BOTH_DELETED = "both_deleted"
    REPLAY_CHANGED = "replay_changed"
    TARGET_CHANGED = "target_changed"
    TEST_INTERACTION = "test_interaction"
    SHARED = "shared"


#: RR42-10 (RF-875): the per-ecosystem test-path conventions as ONE
#: table — (ecosystem, name suffixes, directory components). The
#: hand-maintained tuples grew three times (RR14-22's polyglot _test
#: family, RF-13's jest/vitest dot legs, RR23-32's exact test/tests
#: components) and still missed jest/vitest's DEFAULT match —
#: **/*.{test,spec}.?([mc])[jt]s?(x) and **/__tests__/** — so a
#: React/TypeScript repo (App.test.tsx, __tests__/) discovered ZERO
#: tests: never inventoried, never transplant-signaled.
_JS_TEST_EXTS = ("js", "jsx", "ts", "tsx", "mjs", "cjs", "mts", "cts")
_TEST_PATH_CONVENTIONS: tuple[tuple[str, tuple[str, ...],
                                    tuple[str, ...]], ...] = (
    ("python", ("_test.py",), ("tests", "test")),
    ("go", ("_test.go",), ()),
    ("rust", ("_test.rs",), ()),
    ("c/c++", ("_test.cpp", "_test.cc", "_test.c"), ()),
    ("js/ts _test", ("_test.ts", "_test.js"), ()),
    ("jest/vitest", tuple(f".{kind}.{ext}" for kind in ("spec", "test")
                          for ext in _JS_TEST_EXTS), ("__tests__",)),
)
_TEST_NAME_SUFFIXES = tuple(
    s for _eco, sufs, _dirs in _TEST_PATH_CONVENTIONS for s in sufs)
_TEST_DIR_COMPONENTS = frozenset(
    d for _eco, _sufs, dirs in _TEST_PATH_CONVENTIONS for d in dirs)


#: v1's test-file patterns (python; the languages the corpus
#: exercises most). A path matches when its name starts with
#: test_ , ends with a convention suffix, or lives under a test
#: directory component (the table above).
#: DELIBERATELY BROAD (RR-N-56): this is the PATH-SHAPE predicate the
#: classification guards consume — cluster_repair's test-edit veto
#: (a repair touching tests/data.json never counts) and structural's
#: COMMIT_TEST_ONLY (test-infra assets count) WANT the broad match.
#: The L0 semantic-assurance probe needs EXECUTABILITY, not shape:
#: use :func:`is_executable_test_script`.
def _is_test_path(path: str) -> bool:
    p = PurePosixPath(path)
    name = p.name
    # RR14-22 (Go's in-package _test.go), RF-13 (the jest/vitest dot
    # legs), RR42-10 (.tsx and the module family): the table's suffixes
    if name.startswith("test_") or name.endswith(_TEST_NAME_SUFFIXES):
        return True
    # RR23-32: exact DIRECTORY components, not substrings —
    # '"tests/" in path' matched speedtests/, apitests/ and any
    # parent with the substring (a repair touching those read as a
    # test edit), and the canonical singular test/ convention
    # (test/unit/runner.py — Python/Ruby/C/C++/Go repos alike)
    # matched NOTHING: zero tests discovered for those repos. A
    # directory component in the table (test, tests, __tests__) is
    # the law.
    return bool(set(p.parts[:-1]) & _TEST_DIR_COMPONENTS)


def is_executable_test_script(path: str) -> bool:
    """True only for paths the interpreter can RUN as a behavioral
    probe (RR-N-56): a .py file, not a package marker or a pytest
    fixture-definition module (their bodies execute nothing useful —
    a wasted probe slot each), matching the test-shape predicate.
    The old L0 filter took ANY _is_test_path file: a tests/ asset
    (sample.json, a Makefile, test.c) selected alphabetically before
    the real scripts burned the whole 2-probe budget on SyntaxErrors
    across all four version runs."""
    name = PurePosixPath(path).name
    if not name.endswith(".py"):
        return False
    if name in ("__init__.py", "conftest.py"):
        return False
    return _is_test_path(path)


def _ls_tree_blobs(git: GitBackend, oid: str) -> dict[str, str]:
    """path -> blob sha for one version (a commit or tree oid)."""
    # RR20-31: -z — NUL-separated RAW paths. The default output
    # C-quotes paths carrying tabs/quotes/non-ASCII
    # ("tests/test \"quoted\".py", octal-escaped unicode), and the
    # quoted key both failed the _test suffix checks and could not be
    # fed back to git for the blob read (the transplant engine's
    # capturing test abandoned). -z never quotes (the RR19-60 law).
    res = git._run(["ls-tree", "-r", "-z", oid],
                   what="test discovery: ls-tree")
    if not res.ok:
        raise ValueError(f"the version {oid[:12]} did not "
                         f"read: {res.stderr.strip()[:200]}")
    out: dict[str, str] = {}
    for entry in res.stdout.split("\0"):
        if not entry:
            continue
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if len(parts) >= 3 and parts[1] == "blob":
            out[path] = parts[2]
    return out


@dataclass(frozen=True)
class TestEntry:
    """One test path's presence across the versions (the blob sha
    where present, None where absent) + its provenance."""

    path: str
    source_sha: "str | None"
    replay_sha: "str | None"
    target_sha: "str | None"
    provenance: TestProvenance


@dataclass
class TestInventory:
    """The discovery result. ``entries`` is keyed by path,
    deterministic order; ``candidate_presence`` is REPORTING only
    (a path absent from C that the interesting set contains is
    the transplantation signal)."""

    entries: dict = field(default_factory=dict)
    candidate_presence: dict = field(default_factory=dict)

    def classification(self, path: str) -> TestProvenance:
        return self.entries[path].provenance

    def select(self) -> list[str]:
        """The interesting set: every test whose existence or
        content a branch changed. The SHARED regression net is
        deliberately excluded (selective, not whole-tree)."""
        return sorted(p for p, e in self.entries.items()
                      if e.provenance is not TestProvenance.SHARED)

    #: the deliberately-deleted classes: the branch's own intent
    #: says the test STAYS gone — absence is information, never a
    #: transplant candidate
    _DELIBERATE_DELETIONS = frozenset({
        TestProvenance.REPLAY_DELETED,
        TestProvenance.TARGET_DELETED,
        TestProvenance.BOTH_DELETED,
    })

    def transplant_signals(self) -> list[str]:
        """Interesting tests ABSENT from the candidate WITHOUT a
        deliberate deletion — the tests SA5's transplantation
        must adapt before they can run (a target-added test the
        replayed branch never saw, a changed test whose new
        version C lacks). A test a branch DELETED stays deleted:
        the absence is that branch's intent, information but
        never a transplant candidate.

        RR18-32: the TARGET_DELETED suppression holds only for a
        CLEAN deletion — one R carried forward UNCHANGED. When R
        MODIFIED the test (replay_sha != source_sha) the deletion
        is CONTESTED (a modify/delete conflict): R's modification
        is capturing-test payload — exactly the doctrine's shape
        ("the replayed commit's own capturing test, deleted by the
        target") — and suppressing it dropped the replayed
        branch's newest tests from SA5 whenever upstream happened
        to delete the file. REPLAY_DELETED and BOTH_DELETED stay
        suppressed unconditionally: R's own deletion of its test
        is the replay payload's intent, uncontested by anything T
        did to a file R chose to drop.

        RR16-37: an EMPTY candidate_presence means NO candidate was
        consulted — absence is UNKNOWN, and unknown is not
        absent. Emitting signals then (every entry maps False in
        the old all-False population) would have fabricated a
        transplantation obligation for every interesting test in
        the repository."""
        if not self.candidate_presence:
            return []
        out: list[str] = []
        for p in self.select():
            if self.candidate_presence.get(p):
                continue
            prov = self.entries[p].provenance
            if prov in self._DELIBERATE_DELETIONS:
                if (prov is TestProvenance.TARGET_DELETED
                        and self.entries[p].replay_sha
                        != self.entries[p].source_sha):
                    out.append(p)  # contested: R modified, T deleted
                continue
            out.append(p)
        return sorted(out)

    def to_dict(self) -> dict:
        return {
            "entries": [
                {"path": e.path,
                 "source_sha": e.source_sha,
                 "replay_sha": e.replay_sha,
                 "target_sha": e.target_sha,
                 "provenance": e.provenance.value}
                for e in (self.entries[p] for p in
                          sorted(self.entries))],
            "candidate_presence": dict(self.candidate_presence),
        }


def _classify(s: "str | None", r: "str | None",
              t: "str | None") -> TestProvenance:
    """The provenance from the three trees' blob hashes. TOTAL
    over the 27 combinations and verified exhaustive (the
    S29-321 review's probe): every reachable combination lands
    in exactly one class. (None, None, None) — a path absent
    from all three trees — is UNREACHABLE through discover_tests
    (an inventoried path exists in at least one tree); the
    function answers SHARED there only to stay total, and no
    caller may rely on it."""
    if s is None:
        if r is not None and t is None:
            return TestProvenance.REPLAY_ADDED
        if r is None and t is not None:
            return TestProvenance.TARGET_ADDED
        if r is not None and t is not None:
            return (TestProvenance.BOTH_ADDED_AGREE if r == t
                    else TestProvenance.BOTH_ADDED_DIVERGED)
        return TestProvenance.SHARED      # unreachable via callers
    # s is present. AN EXISTENCE CHANGE IS NEVER SHARED (the
    # fixture's catch, and the doctrine's core): a test a branch
    # DELETED is that branch's provenance regardless of the other
    # side's content — the deletion is the information (the
    # capturing-test shape: the surviving side's copy is exactly
    # what the candidate's tree alone would show, and it lies)
    if r is None and t is None:
        return TestProvenance.BOTH_DELETED
    if r is None:
        return TestProvenance.REPLAY_DELETED
    if t is None:
        return TestProvenance.TARGET_DELETED
    # all three present
    if s == r == t:
        return TestProvenance.SHARED
    if r == s:
        # all-equal was answered above, so t differs here: the target
        # changed while the replay held the source's content
        return TestProvenance.TARGET_CHANGED
    if t == s:
        return TestProvenance.REPLAY_CHANGED
    return TestProvenance.TEST_INTERACTION


def discover_tests(git: GitBackend, *, source_oid: str,
                   replay_oid: str, target_oid: str,
                   candidate_oid: str = "") -> TestInventory:
    """Discover the test files across S/R/T (the ONLY discovery
    sources — the candidate's tree alone lies) and classify each
    by provenance. ``candidate_oid`` (optional) contributes
    PRESENCE REPORTING only. Raises on an unreadable S/R/T (a
    missing anchor is a caller bug); a bogus candidate oid simply
    reports empty presence."""
    s_blobs = _ls_tree_blobs(git, source_oid)
    r_blobs = _ls_tree_blobs(git, replay_oid)
    t_blobs = _ls_tree_blobs(git, target_oid)
    c_blobs: dict[str, str] = {}
    c_ok = False
    if candidate_oid:
        # RR21-25: the candidate leg rode the SAME -z law as S/R/T
        # (RR20-31) — the inline newline-split ls-tree C-QUOTED paths
        # carrying backslashes or non-ASCII ("tests/uni-\303\251.py"),
        # the quoted key never matched the canonical path, and a
        # present test read as MISSING (a false transplant
        # obligation). A bogus candidate oid still reports EMPTY
        # presence (the documented tolerance — _ls_tree_blobs
        # raises, this leg swallows).
        try:
            c_blobs = _ls_tree_blobs(git, candidate_oid)
            c_ok = True
        except ValueError:
            # RR34-31: the read FAILED — unknown is not absent. The
            # old {}-swallow left candidate_oid truthy, presence
            # became a NON-EMPTY all-False dict, RR16-37's empty
            # guard PASSED, and transplant obligations were
            # fabricated from a swallowed infrastructure error —
            # the docstring's own promise is EMPTY presence.
            c_blobs = {}
    paths = {p for p in
             (set(s_blobs) | set(r_blobs) | set(t_blobs))
             if _is_test_path(p)}
    inventory = TestInventory()
    for p in sorted(paths):
        s, r, t = s_blobs.get(p), r_blobs.get(p), t_blobs.get(p)
        inventory.entries[p] = TestEntry(
            path=p, source_sha=s, replay_sha=r, target_sha=t,
            provenance=_classify(s, r, t))
    inventory.candidate_presence = {
        p: (p in c_blobs) for p in inventory.entries} if c_ok else {}
    return inventory
