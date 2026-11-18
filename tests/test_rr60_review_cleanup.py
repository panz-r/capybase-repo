"""The review pass's catches — RR60-04/05's families completed one
tier wider than the reports' rosters (the campaign's own sweep was
narrower than its law, the pattern REPORT-48 itself named).

1. THE PATCH_MAP TIER (never read by any report round): the
   transport path that lands constructed content — parse_patch
   minted the commit's raw hunks (the plan's obligation content),
   mapper's source-version and target-text decodes minted, and the
   landing WROTE strict — so a carrier file's transport rescue
   shipped mojibake (or raised, post-input-fix). The RR60-04
   lineage digest pair also cannot match while the consult's INPUT
   (target_texts) mints — this tier is the pair's missing half.

2. THE UNMERGED LISTING (git_backend): a -z path listing riding the
   shared replace decode — the replay-plan landing's own restore
   loop consumes the minted path keys (the transport restore
   no-ops for a carrier-named conflicted file). The replayed-
   sequence log rode the same decode (advisory tier, paths feed
   the plan machinery's blob lookups).

3. THE STALE FLAG TAGS: thirteen "flag-gated"/"pilot-gated"
   qualifiers on standing mechanisms (the R47 wave-2 sweep grepped
   "default OFF", not the tags) — cleaned; the four survivors name
   real still-off flags or explicit history.
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from capybase.git_backend import GitBackend
from capybase.patch_map.mapper import rescue_bundle
from capybase.patch_map.parser import parse_patch

CONTENT = b'int kept(void) {\n    char *s = "caf\xe9";\n    return 1;\n}\n'
CARRIER_LINE = '    char *s = "caf\udce9";'   # the base content
CHANGED_LINE = '    char *s = "th\udce9";'    # the second commit's


def _content_repo(base: Path) -> GitBackend:
    """A repo whose HEAD commit edits a latin-1-content file."""
    repo = base / "r"
    repo.mkdir()

    def git(*a):
        r = subprocess.run(["git", "-C", str(repo)] + list(a),
                           capture_output=True)
        assert r.returncode == 0, (a, r.stderr.decode()[:120])
    git("init", "-q", "-b", "main")
    git("config", "user.email", "t@t")
    git("config", "user.name", "t")
    (repo / "w.c").write_bytes(CONTENT)
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    # the second commit MODIFIES the carrier line itself — the
    # change rides the hunks (the parse carries changed lines only)
    (repo / "w.c").write_bytes(
        b'int kept(void) {\n    char *s = "th\xe9";\n    return 1;\n}\n')
    git("add", "-A")
    git("commit", "-q", "-m", "second")
    return GitBackend(repo)


@pytest.fixture
def content_repo():
    scratch = Path(tempfile.mkdtemp(prefix="rr60-rev-", dir="/tmp"))
    try:
        yield _content_repo(scratch)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def test_review_parse_patch_carries_the_carrier_hunks(content_repo):
    """THE TIER'S ENTRY: the REAL commit_patch bytes through the REAL
    parse_patch — the hunk content carries the latin-1 byte as a
    carrier (the parent's replace decode minted U+FFFD into the
    obligation content the transport lands)."""
    oid = content_repo.head_oid()
    groups = parse_patch(content_repo.commit_patch(oid))
    assert groups, "the patch parses"
    changed = [ln for g in groups for h in g.changes
               for ln in (*h.deleted_lines, *h.inserted_lines)]
    # (str(groups) cannot work here: CPython reprs lone surrogates
    # as the ESCAPED six-char text, so the raw carrier never
    # appears in the repr string)
    assert CHANGED_LINE in changed, \
        "the carrier line rides the changed hunks"


def test_review_rescue_bundle_target_texts_carry(content_repo):
    """THE PAIR'S MISSING HALF: the REAL rescue_bundle's target texts
    carry the carrier (the lineage consult's digest input and the
    landing's write source — minted at parent, so the RR60-04 digest
    pair could never match for carrier files)."""
    oid = content_repo.head_oid()
    head = content_repo.head_oid()
    bundle = rescue_bundle(content_repo, oid, head)
    assert bundle is not None, "the commit is line-shaped"
    _groups, _mapped, target_texts, target_bytes = bundle
    assert "w.c" in target_texts
    assert CHANGED_LINE in target_texts["w.c"]
    # bytes and text agree on the carrier domain
    assert target_bytes["w.c"].decode(
        "utf-8", "surrogateescape") == target_texts["w.c"]


def test_review_list_unmerged_paths_carries_byte_names():
    """THE UNMERGED LISTING: a real conflicted latin-1-NAMED file —
    the listing's path keys carry the exact bytes (the parent's
    minted keys made the transport landing's restore loop no-op on
    the very file it needed to clear)."""
    scratch = Path(tempfile.mkdtemp(prefix="rr60-rev2-", dir="/tmp"))
    try:
        repo = scratch / "r"
        repo.mkdir()
        name = os.fsdecode(b"src/caf\xe9.c")

        def git(*a):
            r = subprocess.run(["git", "-C", str(repo)] + list(a),
                               capture_output=True)
            assert r.returncode == 0, (a, r.stderr.decode()[:120])
        git("init", "-q", "-b", "main")
        git("config", "user.email", "t@t")
        git("config", "user.name", "t")
        target = repo / name
        target.parent.mkdir()
        target.write_bytes(b"int a(void);\n")
        git("add", "-A")
        git("commit", "-q", "-m", "base")
        git("checkout", "-q", "-b", "side")
        target.write_bytes(b"int a(void);\nint side(void);\n")
        git("add", "-A")
        git("commit", "-q", "-m", "side")
        git("checkout", "-q", "main")
        target.write_bytes(b"int a(void);\nint main_(void);\n")
        git("add", "-A")
        git("commit", "-q", "-m", "main2")
        m = subprocess.run(
            ["git", "-C", str(repo), "merge", "side"],
            capture_output=True)
        assert m.returncode != 0, "the merge must conflict"
        g = GitBackend(repo)
        paths = [u.path for u in g.list_unmerged_paths()]
        assert "src/caf\udce9.c" in paths
    finally:
        shutil.rmtree(scratch, ignore_errors=True)
