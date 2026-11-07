"""M14-2 slice 2 (S30-96): THE RUNTIME TRAJECTORY'S SIBLING
MINING — the families' REAL venue. S30-95's corpus-reach probe
found ONE family-only case in 400: the corpus's CONFLICT-FILE
view under-represents repeated-callsite refactors (each case IS
a conflict region). The full venue is the replayed series' OWN
commits — every commit's complete diff over every path — which
the recovery loop has in hand at runtime: the clean prefix has
replayed, the conflicted commit's diff names the sibling sites
the same edit performed elsewhere.

THE READING LAWS (the module's edges, each one earned):
- PURE MINING STAYS PURE: sibling_evidence mines TEXTS with
  difflib only; THIS layer is the repo-reading seat — one seam,
  the same shape as materialization (plumbing_env, bytes
  end-to-end, never porcelain).
- A MERGE COMMIT IS NEVER MINED (rev-parse sha^2 — the lookahead
  law: a merge is inexpressible as a replay patch; mining its
  first-parent diff would attribute the UPSTREAM side's edits to
  the topic). Named MERGE_SHAPED, counted.
- BYTES END-TO-END: blobs are read as bytes (materialization's
  read_blob) and decoded surrogateescape ONLY at the difflib
  seam; paths are read -z (the quotepath law — a CJK path must
  never compare unequal to itself).
- AN UNREADABLE SIDE IS NEVER AN EMPTY SIDE (S30-96b): a failed
  blob read is distinguished from an absent path by the TREE
  (ls-tree names the entry without reading the blob) — a failed
  after-side would otherwise mine as a fabricated whole-file
  DELETE. Named read_failed, counted; ABSENT is the honest empty
  VALUE (a deleted path's after, an added path's before).
- ROWS AND IDENTITIES BOTH COUNTED: sites/family_sites are row
  counts; site_identities/family_independent are the ladder's
  denominators (the duplication law at the census).
- A BINARY BLOB (a NUL byte) IS NOT TEXT: named binary, counted
  — never fed to difflib as garbage lines.
- THE SIZE BOUND IS ONE CONSTANT: sibling_evidence.MAX_LINES —
  oversized paths are named and counted, never silently dropped
  (the S30-94 find: difflib is quadratic-ish; the corpus's giant
  files grind for minutes).
- EVERY OUTCOME COUNTED: the census carries commits mined /
  merge-shaped / errored, paths mined / binary / oversized, the
  sites and the families with their sites and independent
  supports — a silent exclusion would be a fake zero.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field

from capybase.lookahead import plumbing_env
from capybase.materialization import read_blob
from capybase.sibling_evidence import (
    LADDER_GENERALIZED,
    MAX_LINES,
    mine_call_families,
    mine_multiline_call_families,
    mine_repeated_sites,
)

#: the commit statuses (closed)
C_MINED = "mined"
C_MERGE_SHAPED = "merge_shaped"
C_LISTING_FAILED = "listing_failed"
C_ROOT_COMMIT = "root_commit"
C_ERROR = "error"   # RR35-29: an unresolvable sha — an error, never a root

#: the path statuses (closed)
P_MINED = "mined"
P_BINARY = "binary"
P_OVERSIZED = "oversized"
P_READ_FAILED = "read_failed"


@dataclass
class PathMining:
    """One path's outcome under a commit's full diff."""

    path: str
    status: str = P_MINED
    site_report: object = None   # the SiblingSiteReport (mined)
    families: list = field(default_factory=list)


@dataclass
class CommitMining:
    """One commit's full-diff mining — every changed path."""

    commit: str
    status: str = C_MINED
    paths: list = field(default_factory=list)   # PathMining list
    note: str = ""


@dataclass
class SeriesCensus:
    """The series' fold — every outcome counted, none dropped."""

    commits: int = 0
    merge_shaped: int = 0
    root_commits: int = 0
    errors: int = 0
    paths: int = 0
    mined_paths: int = 0
    binary_paths: int = 0
    oversized_paths: int = 0
    read_failed_paths: int = 0
    paths_with_sites: int = 0
    paths_with_families: int = 0
    sites: int = 0                  # ROWS (repeats summed) — the
    #                               # ladder's denominator is
    #                               # site_identities, never this
    site_identities: int = 0        # distinct pairs (supports)
    families: int = 0
    family_sites: int = 0
    family_independent: int = 0
    truncated_commits: int = 0     # RR25-22: the bound's census


def _changed_paths(repo, sha: str) -> "tuple[str, list]":
    """The commit's changed paths vs its first parent, BYTES -z
    (the quotepath law) — (status, paths); a listing failure is
    the named refusal, never a guess."""
    r = subprocess.run(
        ["git", "-C", str(repo), "diff-tree", "-r", "--root",
         "--no-commit-id", "--name-only", "-z", sha],
        capture_output=True, check=False, env=plumbing_env())
    if r.returncode != 0:
        return C_LISTING_FAILED, []
    return C_MINED, [
        p.decode("utf-8", "surrogateescape")
        for p in r.stdout.split(b"\0") if p]


def _decode(raw: bytes) -> "tuple[str, str]":
    """A blob as (status, text): binary (a NUL byte) is named and
    never fed to difflib; text decodes surrogateescape (the exact
    inverse of an utf-8/surrogateescape encode — round-trip
    bytes)."""
    if b"\x00" in raw:
        return P_BINARY, ""
    return P_MINED, raw.decode("utf-8", "surrogateescape")


def _in_tree(repo, rev: str, path: str) -> bool:
    """True when the path HAS a BLOB entry in the rev's tree (ls-tree
    reads the TREE only — a present-but-unreadable blob still lists).
    The absent/failed disambiguator: a failed read of a blob the tree
    still names is a READ FAILURE, never a fabricated empty side.
    RR22-21: gitlinks (160000 — submodules; git show refuses them,
    live-probed: 'fatal: bad object', rc 128) and trees (040000) are
    NOT blobs — counting them here reported every submodule bump as a
    phantom read failure in the census."""
    r = subprocess.run(
        ["git", "-C", str(repo), "ls-tree", rev, "--", path],
        capture_output=True, check=False, env=plumbing_env())
    if r.returncode != 0 or not r.stdout.strip():
        return False
    # <mode> SP <type> SP <hash> TAB <path> — the MODE names the kind
    mode = r.stdout.split(b"\t", 1)[0].split(b" ")[0]
    return mode in (b"100644", b"100755", b"120000")


def _read_side(repo, rev: str, path: str) -> "tuple[str, str]":
    """One side of a path's diff as (status, text): a successful
    read decodes (binary named); a FAILED read is distinguished
    from an absent path by the tree (the S30-96b find: blob_bytes
    collapses both to b'', and a failed after-side then mines as
    a fabricated whole-file DELETE — false evidence); absent is
    the honest empty VALUE (a deleted path's after-side, an added
    path's before-side)."""
    raw = read_blob(repo, rev, path)
    if raw is None:
        if _in_tree(repo, rev, path):
            return P_READ_FAILED, ""
        return P_MINED, ""          # absent — the empty VALUE
    return _decode(raw)


def mine_commit(repo, sha: str,
                min_repeats: int = LADDER_GENERALIZED
                ) -> CommitMining:
    """Mine ONE commit's FULL diff: every changed path's
    before/after texts into the pure miners (the repeated sites
    AND the call-site families). A merge commit is refused before
    any read (the lookahead law); a deleted path's after-side IS
    the empty string (a VALUE — the delete ops are honest mining
    input), an added path's before-side the same; an UNREADABLE
    side is read_failed — named and counted, never mined."""
    m = CommitMining(commit=sha)
    # a merge is inexpressible as a replay patch — mining its
    # first-parent diff would launder the UPSTREAM side's edits
    # as the topic's own
    probe = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "-q", "--verify",
         f"{sha}^2"], capture_output=True, check=False,
        env=plumbing_env())
    if probe.returncode == 0:
        m.status = C_MERGE_SHAPED
        m.note = "a merge commit's diff is not the topic's edit"
        return m
    # RR19-42: a root commit (or a shallow boundary, which looks like
    # one) has NO parent — diff-tree --root lists the WHOLE tree, and
    # every path's before-side read spawned TWO doomed subprocesses
    # against the invalid 'sha^' and then mined the file as a fabricated
    # add-from-empty (2N processes for N paths). A root commit is an
    # IMPORT, not an edit — the merge refusal's boundary sibling: named
    # and skipped with ONE probe.
    # RR35-29: a sha that resolves to NOTHING fails BOTH probes and
    # used to land in C_ROOT_COMMIT — an ERROR laundered into a
    # positive census claim ("N root commits", a structural fact
    # about the series) under the module's own EVERY-OUTCOME-COUNTED
    # law. Disambiguate with one cheap probe: the sha itself must
    # resolve; only sha-resolves-while-parent-fails is a root.
    sha_probe = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "-q", "--verify",
         f"{sha}"], capture_output=True, check=False,
        env=plumbing_env())
    root_probe = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "-q", "--verify",
         f"{sha}^"], capture_output=True, check=False,
        env=plumbing_env())
    if sha_probe.returncode != 0:
        m.status = C_ERROR
        m.note = ("the sha resolves to nothing (pruned, "
                  "abbreviated, or wrong-repo) — counted as an "
                  "error, never a root")
        return m
    if root_probe.returncode != 0:
        m.status = C_ROOT_COMMIT
        m.note = "a root commit has no parent to diff against"
        return m
    status, paths = _changed_paths(repo, sha)
    m.status = status
    if status != C_MINED:
        m.note = "the changed-path listing failed"
        return m
    for path in paths:
        st0, before = _read_side(repo, f"{sha}^", path)
        if st0 != P_MINED:
            m.paths.append(PathMining(path=path, status=st0))
            continue
        st1, after = _read_side(repo, sha, path)
        if st1 != P_MINED:
            m.paths.append(PathMining(path=path, status=st1))
            continue
        if max(len(before.splitlines()),
               len(after.splitlines())) > MAX_LINES:
            m.paths.append(PathMining(path=path,
                                      status=P_OVERSIZED))
            continue
        report = mine_repeated_sites(path, before, after,
                                     min_repeats=min_repeats)
        fams = mine_call_families(path, before, after,
                                  min_repeats=min_repeats)
        # RR25-22: the MULTI-LINE call families ride too — S30-96
        # measured 137 multi-line call replacements against THREE
        # single-line ones in real sweeps (Rust especially), and
        # the single-line miner alone left them invisible; keys
        # dedup (a family found both ways counts once)
        # RR38-85: the two miners' site sets are DISJOINT BY
        # CONSTRUCTION (single-line takes exact 1:1 replaces,
        # multi-line takes both-sides-multi-line blocks) — the old
        # key-only drop discarded the ENTIRE multi-line repair
        # material for a colliding identity (probed: 3 single-line +
        # 3 multi-line sites kept 3). The FAMILY dedups; the SITES
        # union under the surviving key ("EVERY OUTCOME COUNTED … a
        # silent exclusion would be a fake zero" — the module's own
        # law, previously violated by its own merge).
        by_key = {f.key(): f for f in fams}
        for mf in mine_multiline_call_families(
                path, before, after, min_repeats=min_repeats):
            twin = by_key.get(mf.key())
            if twin is None:
                fams.append(mf)
                by_key[mf.key()] = mf
            else:
                twin.sites = list(twin.sites) + [
                    s for s in mf.sites if s not in twin.sites]
                # the ladder's DENOMINATOR recounts with the union —
                # `independent` is distinct argument SETS over the
                # sites, and the first form left it at the
                # single-line count while the multi-line material
                # joined (the census's family_independent and the
                # support tier under-read every unioned family).
                twin.independent = len(
                    {s.arguments for s in twin.sites})
        m.paths.append(PathMining(path=path, status=P_MINED,
                                  site_report=report,
                                  families=fams))
    return m


def _fold(census: SeriesCensus, m: CommitMining) -> None:
    census.commits += 1
    if m.status == C_MERGE_SHAPED:
        census.merge_shaped += 1
        return
    if m.status == C_ROOT_COMMIT:
        census.root_commits += 1
        return
    if m.status != C_MINED:
        census.errors += 1
        return
    for p in m.paths:
        census.paths += 1
        if p.status == P_BINARY:
            census.binary_paths += 1
            continue
        if p.status == P_OVERSIZED:
            census.oversized_paths += 1
            continue
        if p.status == P_READ_FAILED:
            census.read_failed_paths += 1
            continue
        census.mined_paths += 1
        report = p.site_report
        if report is not None and not report.ambiguous \
                and report.sites:
            census.paths_with_sites += 1
            # ROWS vs IDENTITIES both carried (the duplication
            # law at the census: sites is the row count — the
            # ladder's denominator is site_identities)
            census.sites += sum(s.repeats for s in report.sites)
            census.site_identities += report.independent
        if p.families:
            census.paths_with_families += 1
            census.families += len(p.families)
            census.family_sites += sum(len(f.sites)
                                       for f in p.families)
            census.family_independent += sum(
                f.independent for f in p.families)


def mine_series(repo, shas: list,
                min_repeats: int = LADDER_GENERALIZED
                ) -> "tuple[SeriesCensus, list]":
    """Mine the replayed series' FULL commit diffs in order — the
    runtime venue (the clean prefix replayed; the conflicted
    commit's diff names the siblings). Returns (census,
    CommitMining list); every outcome counted, none dropped."""
    census = SeriesCensus()
    mined: list = []
    # RR25-22: the bound lives HERE as well — TRAJECTORY_MINING_MAX
    # documented this law but only the orchestrator's call site
    # enforced it; the NEAREST commits (the tail) mine, the
    # truncation COUNTED, never silent
    shas = list(shas)
    if len(shas) > TRAJECTORY_MINING_MAX:
        census.truncated_commits = \
            len(shas) - TRAJECTORY_MINING_MAX
        shas = shas[-TRAJECTORY_MINING_MAX:]
    for sha in shas:
        m = mine_commit(repo, sha, min_repeats=min_repeats)
        _fold(census, m)
        mined.append(m)
    return census, mined


#: the conflict-marker prefixes (closed; git emits markers at
#: column 0 — content matching at column 0 is pathological, and
#: the v1 parse accepts that degradation rather than guessing)
_MARKER_OURS = "<<<<<<<"
_MARKER_BASE = "|||||||"
_MARKER_SEP = "======="
_MARKER_END = ">>>>>>>"

#: THE TRAJECTORY MINING BOUND (S30-99b): the sibling stage mines
#: the replayed prefix at the ESCALATION TAIL — an unbounded
#: series would spend unbounded wall-time there (the M10-16
#: wall-time law's class). The NEAREST commits are the relevant
#: siblings; the truncation is COUNTED, never silent.
TRAJECTORY_MINING_MAX = 32


def _is_sep(ln: str) -> bool:
    """RR25-22: the separator is EXACTLY seven '=' — git never
    labels it. startswith matched RST/Markdown section underlines
    of 8+ '=' inside ours/base, flipped the state to theirs early,
    and fed ours code plus the raw '=======' marker itself into
    the theirs side."""
    return ln.rstrip("\r\n") == _MARKER_SEP


def theirs_sides(repo, path: str) -> list:
    """The THEIRS-side line lists of a conflicted worktree file's
    marker hunks — the lines between ======= and >>>>>>> per hunk
    (the S30-97 conflict-local correlation's evidence: a site
    whose realization the conflict REJECTED appears there; a
    site that applied elsewhere does not). diff3's base section
    (||||||| ... =======) is skipped. An UNTERMINATED final hunk
    still yields its collected side (the S30-97b law: the theirs
    text is real — never silently dropped). Binary, absent, or
    marker-free files read [] — the honest empty, never a guess.
    BYTES end-to-end (surrogateescape) like every read here."""
    from pathlib import Path
    try:
        raw = (Path(repo) / path).read_bytes()
    except OSError:
        return []
    if b"\x00" in raw:
        return []
    lines = raw.decode("utf-8", "surrogateescape") \
        .splitlines(keepends=True)
    sides: list = []
    state = "outside"     # outside | hunk | base | theirs
    cur: list = []
    for ln in lines:
        if state == "outside":
            if ln.startswith(_MARKER_OURS):
                state = "hunk"
        elif state == "hunk":
            if ln.startswith(_MARKER_BASE):
                state = "base"
            elif _is_sep(ln):
                state = "theirs"
                cur = []
            elif ln.startswith(_MARKER_END) \
                    or ln.startswith(_MARKER_OURS):
                # RR25-22: a MALFORMED hunk (end or a fresh start
                # with no separator) must not stick the walk in
                # hunk/base forever, corrupting every later hunk
                state = "outside" if ln.startswith(_MARKER_END) \
                    else "hunk"
        elif state == "base":
            if _is_sep(ln):
                state = "theirs"
                cur = []
            elif ln.startswith(_MARKER_END) \
                    or ln.startswith(_MARKER_OURS):
                state = "outside" if ln.startswith(_MARKER_END) \
                    else "hunk"
        else:              # theirs
            if ln.startswith(_MARKER_END):
                sides.append(cur)
                cur = []
                state = "outside"
            else:
                cur.append(ln)
    if state == "theirs" and cur:
        sides.append(cur)  # unterminated at EOF — the collected
        #                  # theirs text is still real (never a
        #                  # silent drop)
    return sides
