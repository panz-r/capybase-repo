"""C-0A2 (S30-78): ANCESTRY-PRESERVING MATERIALIZATION — the
per-case repo built from the REAL repository's ancestry via the
case's anchors, replacing (for anchored cases) the flattened
three-synthetic-commit shape C-0A1 proved cannot rewind.

THE ANCHORS: the case's merge_sha names the historical merge
commit in the source clone; its parents ARE the sides — merge^1
the upstream tip, merge^2 the topic tip — and their merge-base
the base. The topic series (base..merge^2, first-parent order)
is the REAL replay series the M13 recovery loop operates on.

THE REPOSITORY IDENTITY CHECK (S30-8's point 4): a wrong
repository, a shallow clone, a rewritten history, or a missing
object all read as ANCHOR-NOT-USABLE — content-addressed shas
resolve only in the repository that actually has them (the
--verify + return-code discipline; an echo never passes for a
resolution). THE FALLBACK IS EXPLICIT AND REASONED, never
silent: an unusable anchor materializes LEGACY_FLATTENED with
the reason recorded (and during an M13-capable evaluation an
anchored case NEVER quietly switches representations).

THE MATERIALIZATION: the working repo reaches the source's
objects through the alternates file (pure object reads — the
lookahead's discipline), local refs name the real commits, the
topic checks out, and `git rebase <upstream>` reproduces the
conflict through the REAL ancestry. The mode gates on THE CASE'S
conflict actually reproducing: a rebase that stops in conflict at
the anchored path, AT THE TOPIC TIP, with the replay's 3-way base
equal to the merge-base's content there (the case-equivalence
gate — a stop anywhere else replays a DIFFERENT triple than the
case's, and an oracle would then score the wrong conflict).
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

from capybase.lookahead import plumbing_env

#: the mode vocabulary (closed, per S30-8)
SERIES_CONTEXT = "series_context"
LEGACY_FLATTENED = "legacy_flattened"

#: git's unmerged XY codes (status --porcelain's conflict class) —
#: ONE tuple for both readers (the case path's conflicted filter and
#: the sibling resolver's conflicted check): a future class lands in
#: both or neither, or the two disagree about whether a stop is
#: conflicted.
UNMERGED_XY_CODES = ("DD", "AU", "UD", "UA", "DU", "AA", "UU")


def _status_records(stdout: bytes):
    """The records of a ``status --porcelain -z`` output, ``(XY, path)``
    in order — ONE walk of the record grammar for both readers. A
    rename's ORIG_PATH rides as a second NUL token, a CONTINUATION of
    its record and never its own; it is stepped over. A flat read over
    every token took such a tail for a record whenever its first two
    characters spelled an unmerged code."""
    tokens = stdout.split(b"\0")
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        i += 1
        if not tok:
            continue
        xy = tok[0:2].decode("ascii", "replace")
        if "R" in xy:
            i += 1
            continue
        yield xy, tok[3:].decode("utf-8", "surrogateescape")


@dataclass
class AnchorCheck:
    """The repository-identity check over the case's anchors."""

    usable: bool = False
    reason: str = ""
    merge_sha: str = ""
    upstream_sha: str = ""    # merge^1 — the upstream tip
    topic_sha: str = ""       # merge^2 — the topic tip
    base_sha: str = ""        # the merge-base of the sides
    topic_series_length: int = 0   # base..topic commits


def _git(repo, *args):
    # the scratch invariants (rerere OFF, the pinned machinery
    # identity, plumbing_env, the canonical runner's legs) have ONE
    # spelling — git_backend.scratch_git; this wrapper is the
    # module's name for it.
    from capybase.git_backend import scratch_git
    return scratch_git(repo, *args)


def read_blob(repo, rev, path):
    """A path's blob BYTES at a commit, or None when the read
    fails (the object unreadable OR the path absent — the CALLER
    disambiguates; S30-96b: the runtime sibling mining must never
    read a failed after-side as a fabricated whole-file delete).
    Never a decode: a BINARY blob crashes nothing. Under the wall:
    in a partial clone the read is a lazy promisor fetch."""
    from capybase.git_backend import run_git_bytes
    r = run_git_bytes(repo, "show", f"{rev}:{path}", env=plumbing_env())
    return r.stdout if r.returncode == 0 else None


def blob_in_tree(repo, rev: str, path: str) -> bool:
    """True when the path HAS a BLOB entry in the rev's tree (ls-tree
    reads the TREE only — a present-but-unreadable blob still lists).
    The absent/failed disambiguator: a failed read of a blob the tree
    still names is a READ FAILURE, never a fabricated empty side.
    RR22-21: gitlinks (160000 — submodules; git show refuses them,
    live-probed: 'fatal: bad object', rc 128) and trees (040000) are
    NOT blobs — counting them here reported every submodule bump as a
    phantom read failure in the census. Lives beside read_blob (moved
    from sibling_runtime for RR38-94): every caller that must tell a
    deleted path from a failed read uses this one test."""
    from capybase.git_backend import run_git_bytes
    r = run_git_bytes(repo, "ls-tree", rev, "--", path, env=plumbing_env())
    if r.returncode != 0 or not r.stdout.strip():
        return False
    # <mode> SP <type> SP <hash> TAB <path> — the MODE names the kind
    mode = r.stdout.split(b"\t", 1)[0].split(b" ")[0]
    return mode in (b"100644", b"100755", b"120000")


def blob_bytes(repo, rev, path):
    """A path's blob BYTES at a commit — b'' when the read fails
    in ANY way (a deleted path IS the empty content; a show
    failure is not an error — the S30-78b law) and never a
    decode: a BINARY conflict blob crashes no comparison (the
    S30-80 scan's find — a text=True read died on byte 0xab);
    byte-exact equality is the contract. PUBLIC since S30-96: the
    runtime sibling mining reads commit blobs through the same
    law — but through read_blob where the absent/failed
    DISTINCTION carries evidence."""
    raw = read_blob(repo, rev, path)
    return raw if raw is not None else b""


def _case_bytes(text: str) -> bytes:
    """A case text as comparable bytes (surrogateescape: the exact
    inverse of a surrogateescape decode — a text that round-tripped
    binary content reproduces its ORIGINAL bytes; any other
    mismatching text fails the comparison honestly, never
    crashes)."""
    return text.encode("utf-8", "surrogateescape")


def _ensure_series_objects(source_repo, base_sha, upstream_sha,
                           topic_sha):
    """THE PARTIAL-CLONE GATE (the S30-80 regression's find: 21/33
    admissible cases died here). A blob:none promisor clone has
    commits and TREES locally but fetches BLOBS lazily — a read in
    the SOURCE triggers that fetch (why the anchor check works),
    but the target borrowing objects through alternates is NOT
    promisor: its checkout silently SKIPS unfetchable blobs (a
    dirty worktree of phantom deletions) and the rebase then
    refuses on unstaged changes. Materialize the series' object
    closure IN THE SOURCE first — rev-list --objects --no-walk
    over the series commits piped to cat-file --batch-check, the
    promisor's own batched lazy fetch (the same fetch any git show
    of these blobs would trigger, bounded to the series). Returns
    (ok, reason); a failure is the named refusal, never a silent
    dirty checkout."""
    series = _git(source_repo, "rev-list", "--reverse",
                  "--first-parent", f"{base_sha}..{topic_sha}")
    if series.returncode != 0:
        return False, "the series listing failed"
    # the UPSTREAM side's DIFF-INTRODUCED objects (the RANGE form:
    # reachable from base..upstream minus base's closure — the
    # rebase reads these for patch-id/skip analysis; the S30-80
    # find: cython-0032's rebase died on a blob in an upstream-side
    # commit's tree. The range form, not per-commit closures: the
    # php clones' upstream sides are huge, and --no-walk over
    # every upstream commit lists each full tree per commit — the
    # S30-80 phase-2 run HUNG on exactly that). base's own closure
    # comes from the topic-side listing below, so the union is
    # complete.
    ups = _git(source_repo, "rev-list", "--objects",
               f"{base_sha}..{upstream_sha}")
    if ups.returncode != 0:
        return False, "the upstream series listing failed"
    shas = [base_sha, upstream_sha, *series.stdout.split()]
    rl = _git(source_repo, "rev-list", "--objects",
              "--no-walk=unsorted", *shas)
    # rev-list --objects emits "<sha> <path>" lines — feed the
    # batch check BARE shas (a path-bearing line resolves as a
    # revision spec and reads "missing"), deduped (a blob appears
    # once per commit that reaches it)
    lines = []
    if rl.returncode == 0:
        lines += [ln.split()[0]
                  for ln in rl.stdout.splitlines() if ln.strip()]
    lines += [ln.split()[0]
              for ln in ups.stdout.splitlines() if ln.strip()]
    bare = "\n".join(dict.fromkeys(lines))
    # RR28-12: the batch check performs the PROMISOR'S OWN LAZY
    # FETCH — network-capable when the promisor is a remote, and the
    # bounded-execution convention for plumbing applies (the RR7-38
    # "deliberately unbounded" doctrine covers COMPILER runs only).
    # A stalled promisor (dead VPN, hung mirror) wedged the gate
    # until the case wall burned — the R34-F2 pattern here: an
    # env-overridable wall breaching into the named refusal the
    # failure branch below already carries. The wall must kill the
    # WHOLE GROUP: cat-file serves the batch by spawning `git fetch`
    # as a child, and that grandchild holds the captured pipes —
    # subprocess.run killed only the direct child and then blocked
    # on communicate() until the pipes closed, parking the call
    # past the wall in the one scenario the wall was built for (the
    # bounded runner kills the group before it reads).
    import os as _os
    import math as _math
    try:
        _fetch_wall = float(_os.environ.get(
            "CAPYBASE_PROMISOR_FETCH_WALL", "300"))
        # RR33-30: float() catches only ValueError — inf/nan escaped
        # as OverflowError/TypeError from the runner's timeout,
        # crashing materialize_series_context before its fallback;
        # 0 silently REMOVED the wall RR28-12 built. Non-finite or
        # non-positive reads as the documented default (RR33-07's
        # clamp form).
        if not _math.isfinite(_fetch_wall) or _fetch_wall <= 0:
            _fetch_wall = 300.0
    except ValueError:
        _fetch_wall = 300.0
    from capybase.process_hygiene import _run_bounded
    batch, _expired = _run_bounded(
        ["git", "-C", str(source_repo), "cat-file", "--batch-check"],
        timeout=_fetch_wall or None, cwd=None, env=plumbing_env(),
        input=bare, text=True)
    if _expired:
        return False, ("the promisor's lazy fetch breached the "
                       f"wall ({_fetch_wall:.0f}s; "
                       "CAPYBASE_PROMISOR_FETCH_WALL) — the series' "
                       "blobs are not locally available (stalled "
                       "promisor)")
    if (rl.returncode != 0 or batch.returncode != 0
            or " missing" in batch.stdout):
        # one named class, two triggers: the object WALK itself
        # dies on a missing blob, or the batch check (with the
        # promisor's lazy fetch) cannot produce them
        return False, ("the source clone's objects are incomplete "
                       "— the series' blobs are not locally "
                       "available (partial clone; listing or lazy "
                       "fetch failed)")
    return True, ""


def verify_anchor(source_repo, merge_sha: str,
                   case_path: str = "",
                   current_text: str = "",
                   replayed_text: str = "") -> AnchorCheck:
    """The anchor + repository-identity check: the merge resolves,
    has BOTH parents (it is a merge), the merge-base resolves, and
    the topic series is non-empty. THE PARENT-ORDER LAW: merge
    parents' ORDER is not a side assignment (a merge made on the
    topic branch has the topic tip as ^1; one made on the upstream
    has it as ^2) — the sides are assigned BY THE CASE TEXTS: the
    parent whose anchored-path content matches case.current is the
    upstream side; the one matching case.replayed is the topic.
    Anything else reads ANCHOR-NOT-USABLE with the reason."""
    check = AnchorCheck(merge_sha=merge_sha or "")
    if not merge_sha:
        check.reason = "no merge_sha anchor on the case"
        return check
    if not case_path:
        check.reason = (
            "the side assignment needs the anchored path — "
            "parent ORDER is not a side assignment")
        return check
    if current_text == replayed_text:
        # an empty/identical PAIR cannot distinguish the sides —
        # but ONE empty side is legitimate (a DELETED side's Case
        # text IS empty; the delete-vs-rewrite corpus class rides
        # exactly here)
        check.reason = (
            "the case texts are indistinguishable — the sides "
            "cannot be assigned")
        return check
    r = _git(source_repo, "rev-parse", "--verify",
             f"{merge_sha}^{{commit}}")
    if r.returncode != 0:
        check.reason = (
            "merge_sha does not resolve in this repository — wrong "
            "repository, shallow clone, rewritten history, or "
            "missing object (content-addressed identity)")
        return check
    merge = r.stdout.strip()
    check.merge_sha = merge
    p1 = _git(source_repo, "rev-parse", "--verify",
              f"{merge}^1^{{commit}}")
    p2 = _git(source_repo, "rev-parse", "--verify",
              f"{merge}^2^{{commit}}")
    if p1.returncode != 0 or p2.returncode != 0:
        check.reason = (
            "the anchor is not a merge commit with both parents — "
            "no two-sided ancestry to materialize")
        return check
    # RR25-14: an octopus merge (>2 parents) resolves ^1 and ^2
    # fine — but the case's triple is a TWO-parent merge's
    # semantics; a 3-way merge-base over extra parents is not the
    # case's conflict
    p3 = _git(source_repo, "rev-parse", "--verify",
              f"{merge}^3^{{commit}}")
    if p3.returncode == 0:
        check.reason = (
            "the anchor is an octopus merge (more than two "
            "parents) — only two-parent merges materialize")
        return check
    parents = (p1.stdout.strip(), p2.stdout.strip())
    # THE DATA-DRIVEN SIDE ASSIGNMENT (by the case texts, as bytes)
    cur_b = _case_bytes(current_text)
    rep_b = _case_bytes(replayed_text)
    sides = {}
    for parent in parents:
        # RR38-94: a FAILED read is not an empty side — blob_bytes
        # folds both into b"", and a pruned parent blob then matched an
        # empty case side and read 'verified' with a parent whose
        # content was never read (its own docstring routes callers
        # whose absent/failed distinction carries evidence through
        # read_blob). An ABSENT path stays the honest empty side (the
        # delete-vs-rewrite class); a path the tree names but the read
        # cannot produce refuses by name.
        content = read_blob(source_repo, parent, case_path)
        if content is None:
            # absence is only TRUE absence when the tree itself lists
            # cleanly — a pruned TREE object fails ls-tree too, and
            # read as "absent" it re-armed the same false verification
            if _git(source_repo, "ls-tree", parent, "--",
                    case_path).returncode != 0:
                check.reason = (
                    f"the anchor's parent {parent[:12]} cannot list "
                    f"{case_path} (its tree cannot be read) — a "
                    "missing object (shallow or partial clone), not a "
                    "side mismatch")
                return check
            if blob_in_tree(source_repo, parent, case_path):
                check.reason = (
                    f"the anchor's parent {parent[:12]} names "
                    f"{case_path} but its blob cannot be read — a "
                    "missing object (shallow or partial clone), not a "
                    "side mismatch")
                return check
            content = b""
        if content == cur_b:
            sides["upstream"] = parent
        elif content == rep_b:
            sides["topic"] = parent
    if "upstream" not in sides or "topic" not in sides:
        check.reason = (
            "the anchor's parents do not match the case texts at "
            f"{case_path} — the sides cannot be assigned")
        return check
    check.upstream_sha = sides["upstream"]
    check.topic_sha = sides["topic"]
    mb = _git(source_repo, "merge-base",
              check.upstream_sha, check.topic_sha)
    if mb.returncode != 0 or not mb.stdout.strip():
        check.reason = "no merge-base between the anchor's parents"
        return check
    check.base_sha = mb.stdout.strip()
    series = _git(source_repo, "rev-list", "--reverse",
                  "--first-parent",
                  f"{check.base_sha}..{check.topic_sha}")
    if series.returncode != 0 or not series.stdout.strip():
        check.reason = (
            "the topic series is empty — no commits to replay")
        return check
    check.topic_series_length = len(series.stdout.split())
    check.usable = True
    check.reason = "verified"
    return check


@dataclass
class MaterializationResult:
    """One case's materialization outcome."""

    mode: str = LEGACY_FLATTENED   # SERIES_CONTEXT | LEGACY_FLATTENED
    reason: str = ""
    anchor: "AnchorCheck | None" = None
    series_length: int = 0
    # TRIAL-R58 IC-SIBLING-CONFLICTS: the non-case conflicted paths
    # resolved from the merge commit's own blobs (the human's fix to
    # files outside the case's conflict — the S30-233 leak doctrine),
    # with "-"-prefixed entries for siblings the merge DELETED.
    siblings: "list[str] | None" = None


def _path_in_tree(target_repo, merge_sha: str, path: str) -> bool:
    """RR57-51: presence of ANY entry kind at the path in the merge's
    tree (ls-tree non-empty) — the deletion arm's disambiguator. A
    kept GITLINK sibling (mode 160000; submodule commits live in the
    submodule's ODB, so ``git show`` fails 'bad object' on them,
    live-probed in RR22-21) is PRESENT: blob_in_tree answers False
    for gitlinks by its own census law, which is the wrong predicate
    here — this seat asks 'did the merge keep the path at all?'."""
    from capybase.git_backend import run_git_bytes
    r = run_git_bytes(target_repo, "ls-tree", merge_sha, "--", path,
                      env=plumbing_env())
    return r.returncode == 0 and bool(r.stdout.strip())


def _resolve_sibling_conflicts(target_repo, merge_sha: str,
                               conflict_path: str) -> list:
    """TRIAL-R58 IC-SIBLING-CONFLICTS + TRIAL-R61 IC-SIBLING-FALLBACK:
    every porcelain-unmerged path that is NOT the case path gets the
    MERGE COMMIT's own blob written and staged — the human's fix to
    files outside the case's conflict (the S30-233 leak doctrine); a
    sibling the merge DELETED is git rm'd ("-"-prefixed). Runs on ANY
    stopped real-ancestry rebase (the series path AND the armed
    fallback's — R61's two UNVERIFIED rows rode the fallback, whose
    rebase conflicts on siblings just the same and had no pass). The
    case path stays unmerged: the orchestrator's to resolve.

    RR57-50/51/52: the porcelain parses through run_git_bytes (a
    path never passes the replace-decode decoder — a non-UTF-8
    sibling filename mangled `p`, the show failed, and the DELETION
    arm fired on a KEPT file); a rename record's ORIG_PATH tail is
    consumed as its continuation (``status -z`` emits ``XY new\\0
    orig\\0`` — the bare tail token masqueraded as a status record
    whenever the path's first two chars spelled one); the blob read
    rides the wall (run_git_bytes — a hung ``git show`` on NFS
    alternates stalled wall-less, RF-870's own lesson); the ``git
    add`` returncode is CHECKED (no record claims a staged
    resolution while the index stays unmerged); and the deletion arm
    fires only on TREE-PROVEN absence — a kept-but-unreadable
    sibling (the gitlink class) is recorded ``+?``, never rm'd with
    a lying ``-`` record."""
    resolutions: list = []
    if not conflict_path:
        return resolutions
    from capybase.git_backend import run_git_bytes
    from pathlib import Path
    st = run_git_bytes(target_repo, "-c", "rerere.enabled=false",
                       "status", "--porcelain", "-z",
                       env=plumbing_env())
    if st.returncode != 0:
        return resolutions
    for xy, p in _status_records(st.stdout):
        if xy not in UNMERGED_XY_CODES:
            continue
        if not p or p == conflict_path:
            continue
        blob = run_git_bytes(
            target_repo, "show", f"{merge_sha}:{p}",
            env=plumbing_env())
        target_file = os.path.join(str(target_repo), p)
        if blob.returncode == 0:
            # the backend's write (temp + replace, the artifact-write law):
            # a write that fails part-way leaves whatever stood there as
            # it was, where the in-place open truncated it first
            from capybase.git_backend import replace_worktree_file
            replace_worktree_file(Path(target_file), blob.stdout)
            if _git(target_repo, "add", "--", p).returncode == 0:
                resolutions.append(p)
            # a failed add leaves the sibling honestly unmerged and
            # unnamed — no record claims a staged resolution
        elif not _path_in_tree(target_repo, merge_sha, p):
            # tree-proven absence: the merge DELETED the sibling —
            # the human's resolution is its absence
            if _git(target_repo, "rm", "-q", "--", p
                    ).returncode == 0:
                resolutions.append(f"-{p}")
        else:
            # present but unreadable — the kept-GITLINK class (git
            # show refuses submodule commits): NEVER rm a kept path;
            # the loud "+?" form names the unreadable sibling
            resolutions.append(f"+?{p}")
    return resolutions


def materialize_series_context(source_repo, merge_sha: str,
                               target_repo,
                               conflict_path: str = "",
                               current_text: str = "",
                               replayed_text: str = ""
                               ) -> MaterializationResult:
    """Build the working repo from the REAL ancestry: alternates
    to the source's objects, local refs naming the real commits,
    the topic checked out, `git rebase <upstream>` driving the
    conflict through the real history. The mode gates on the
    rebase ACTUALLY stopping in conflict (at conflict_path when
    given); anything else is an explicit, reasoned fallback."""
    check = verify_anchor(source_repo, merge_sha,
                          case_path=conflict_path,
                          current_text=current_text,
                          replayed_text=replayed_text)
    if not check.usable:
        return MaterializationResult(
            mode=LEGACY_FLATTENED,
            reason=f"anchor not usable: {check.reason}",
            anchor=check)
    # THE CASE-EQUIVALENCE GATE (the replay's 3-way must BE the
    # case's): the case's triple is the merge's (merge-base,
    # upstream, topic TIP); a per-commit replay reaches the tip's
    # pick with the tip's PARENT as its base — the case reproduces
    # only when that parent still carries the merge-base's content
    # at the anchored path (content-compared, so a touch-and-revert
    # intermediate still passes; any net change refuses). Without
    # this gate the stopped conflict would carry a DIFFERENT base
    # text than the case's — resolvable git output that is not THE
    # case, and an oracle that scores the wrong triple.
    if blob_bytes(source_repo, f"{check.topic_sha}^",
                   conflict_path) != blob_bytes(
            source_repo, check.base_sha, conflict_path):
        return MaterializationResult(
            mode=LEGACY_FLATTENED,
            reason=("an intermediate series commit changed the "
                    "anchored path — the case's conflict does not "
                    "reproduce through a per-commit replay"),
            anchor=check)
    ok, why = _ensure_series_objects(
        source_repo, check.base_sha, check.upstream_sha,
        check.topic_sha)
    if not ok:
        return MaterializationResult(
            mode=LEGACY_FLATTENED, reason=why, anchor=check)
    # THE TARGET CONTRACT: build only into an EMPTY directory, and
    # never leave a partial build behind — a refusal (or a crash)
    # returns the caller's world EXACTLY as found, so a fallback
    # builder starts clean (SA18's destructive-materialize law; the
    # S30-79 live probe caught the pollution: a post-build refusal
    # left a topic-initialized mid-rebase repo that broke the
    # flattened fallback's `checkout main`). RR25-14: "exactly as
    # found" includes the target DIRECTORY itself — callers
    # routinely pre-create it (TemporaryDirectory, tmp_path), and
    # the cleanup used to rmtree it out from under them; a FILE at
    # the target path is a refusal (listdir used to crash on it).
    preexisted_dir = os.path.isdir(target_repo)
    if os.path.exists(target_repo) and not preexisted_dir:
        return MaterializationResult(
            mode=LEGACY_FLATTENED,
            reason=("the target exists and is not a directory — "
                    "refusing to build over a file"),
            anchor=check)
    if preexisted_dir and os.listdir(target_repo):
        return MaterializationResult(
            mode=LEGACY_FLATTENED,
            reason=("the target directory is not empty — refusing "
                    "to build over a populated workspace"),
            anchor=check)
    result = None
    try:
        os.makedirs(target_repo, exist_ok=True)
        # RR25-14: the target repo speaks the SOURCE's object
        # format (lookahead._Scratch's law) — a hardcoded SHA-1
        # init against a SHA-256 source made every update-ref fail
        # SILENTLY (64-char OIDs into a 40-char repo) and the
        # rebase then declined with a misleading reason
        fmt = _git(source_repo, "rev-parse",
                   "--show-object-format").stdout.strip()
        init_cmd = ["init", "-q", "-b", "topic"]
        if fmt == "sha256":
            init_cmd.insert(1, "--object-format=sha256")
        r_init = _git(target_repo, *init_cmd)
        if r_init.returncode != 0:
            raise RuntimeError(
                f"git init failed in the target: "
                f"{r_init.stderr.strip()[:120]}")
        objects = _git(source_repo, "rev-parse", "--git-path",
                       "objects").stdout.strip()
        info = os.path.join(str(target_repo), ".git", "objects",
                            "info")
        os.makedirs(info, exist_ok=True)
        src_objects = os.path.abspath(
            os.path.join(str(source_repo), objects))
        with open(os.path.join(info, "alternates"), "w") as fh:
            fh.write(src_objects + "\n")
        # local refs naming the REAL commits (objects borrowed);
        # RR25-14: the exit codes CHECKED — a failed update-ref or
        # checkout is infrastructure failure, named loudly, never
        # a silently-wrong fallback reason further downstream
        for ref, sha in (("refs/heads/upstream",
                          check.upstream_sha),
                         ("refs/heads/topic", check.topic_sha)):
            r_ref = _git(target_repo, "update-ref", ref, sha)
            if r_ref.returncode != 0:
                raise RuntimeError(
                    f"update-ref {ref} failed: "
                    f"{r_ref.stderr.strip()[:120]}")
        r_co = _git(target_repo, "checkout", "-q", "topic")
        if r_co.returncode != 0:
            raise RuntimeError(
                f"checkout topic failed: "
                f"{r_co.stderr.strip()[:120]}")
        r = _git(target_repo, "rebase", "upstream")
        if r.returncode < 0:
            # the git wall (CAPYBASE_GIT_WALL) or a signal ended the
            # rebase mid-flight: a half-built state is no evidence
            # either way, and the generic reasons below would mislabel
            # it ("failed without a conflict state" / "stopped before
            # the tip")
            result = MaterializationResult(
                mode=LEGACY_FLATTENED,
                reason=(f"the real-ancestry rebase did not complete "
                        f"(rc {r.returncode}: "
                        f"{r.stderr.strip()[:80]})"),
                anchor=check)
            return result
        if r.returncode == 0:
            result = MaterializationResult(
                mode=LEGACY_FLATTENED,
                reason=("the real-ancestry rebase did not conflict "
                        "— the case's conflict is not reproducible "
                        "through this anchor"),
                anchor=check)
            return result
        rebase_state = os.path.join(
            str(target_repo), ".git", "rebase-merge")
        if not os.path.isdir(rebase_state):
            result = MaterializationResult(
                mode=LEGACY_FLATTENED,
                reason="the rebase failed without a conflict state",
                anchor=check)
            return result
        # the stop must BE the tip pick (the case-equivalence
        # gate's runtime belt-and-braces): a stop before the tip
        # leaves later picks in the todo, and the consumer's
        # `rebase --continue` would replay them — a DIFFERENT
        # conflict (and possibly more of them) than the case's
        rh = _git(target_repo, "rev-parse", "--verify",
                  "REBASE_HEAD^{commit}")
        if rh.returncode != 0 or rh.stdout.strip() != check.topic_sha:
            result = MaterializationResult(
                mode=LEGACY_FLATTENED,
                reason=("the rebase stopped before the topic tip — "
                        "the stopped conflict is not the case's"),
                anchor=check)
            return result
        if conflict_path:
            on_disk = os.path.join(str(target_repo), conflict_path)
            try:
                text = open(on_disk, encoding="utf-8",
                            errors="replace").read()
            except OSError:
                # a modify/delete conflict may leave the file
                # ABSENT — the conflicted STATUS below decides, not
                # the file
                text = ""
            if "<<<<<<<" not in text:
                # the delete-class shape carries NO markers: the
                # file sits in a conflicted porcelain state instead.
                # RR17-38: -z — paths arrive NUL-separated and
                # UNQUOTED. Porcelain v1 QUOTES spaced paths (even
                # with core.quotePath=false, live-probed) and
                # octal-escapes non-ASCII by default, so a raw ==
                # on ln[3:] missed every special path and the
                # materializer falsely fell back to LEGACY_FLATTENED
                # (dropping the series ancestry) for exactly the
                # paths whose names need it most. The parsing rides
                # run_git_bytes with surrogateescape, as the twin
                # below (RR57-50): the replace-decode runner minted
                # U+FFFD into a non-UTF-8 name and it never equaled
                # the case's (surrogateescape) path — the same false
                # fallback for exactly that class; and the return
                # code is CHECKED like the twin's (a timed-out
                # status — rc −1, empty output — read "not
                # conflicted" too). The records are read through the
                # twin's walk: a rename's continuation is no record.
                from capybase.git_backend import run_git_bytes
                st = run_git_bytes(target_repo,
                                   "-c", "rerere.enabled=false",
                                   "status", "--porcelain", "-z",
                                   env=plumbing_env())
                conflicted = st.returncode == 0 and any(
                    xy in UNMERGED_XY_CODES and p == conflict_path
                    for xy, p in _status_records(st.stdout))
                if not conflicted:
                    result = MaterializationResult(
                        mode=LEGACY_FLATTENED,
                        reason=(f"neither markers nor a conflicted "
                                f"status at the anchored path "
                                f"{conflict_path}"),
                        anchor=check)
                    return result
        # TRIAL-R58 IC-SIBLING-CONFLICTS (protobuf-0046's forensics):
        # a multi-conflict topic (a Piper sync) stops the rebase with
        # EVERY sibling file marker-laden; the case models only
        # conflict_path, and the markers stood into the toolchain
        # probe — all three texts failed IDENTICALLY on
        # descriptor.pb.cc, a file whose real commits (the merge,
        # both parents, the base) are all CLEAN: the tree_unbuildable
        # verdict read OUR construction, not the corpus. The
        # resolution is the merge commit's own blob — the human's fix
        # to files outside the case's conflict, the S30-233 leak
        # doctrine the both_changed overlays already follow ("a
        # narrow leak, the price of a tree that builds"). The case
        # path stays unmerged: it is the orchestrator's to resolve.
        sibling_resolutions = _resolve_sibling_conflicts(
            target_repo, merge_sha, conflict_path)
        result = MaterializationResult(
            mode=SERIES_CONTEXT,
            reason=("materialized from the real ancestry"
                    + (f" (+{len(sibling_resolutions)} sibling "
                       "conflict(s) resolved from the merge)"
                       if sibling_resolutions else "")),
            anchor=check,
            series_length=check.topic_series_length,
            siblings=sibling_resolutions or None)
        return result
    finally:
        # leave-no-trace on every non-success path (and on a crash).
        # RR25-14: a PRE-EXISTING target directory is the caller's
        # — clear what we built inside it and hand it back EMPTY,
        # exactly as found; only a directory WE created is removed
        if ((result is None or result.mode != SERIES_CONTEXT)
                and os.path.exists(target_repo)):
            if preexisted_dir:
                for child in os.listdir(target_repo):
                    child_path = os.path.join(str(target_repo),
                                              child)
                    if os.path.isdir(child_path) \
                            and not os.path.islink(child_path):
                        shutil.rmtree(child_path,
                                      ignore_errors=True)
                    else:
                        try:
                            os.unlink(child_path)
                        except OSError:
                            pass
            else:
                shutil.rmtree(target_repo, ignore_errors=True)
