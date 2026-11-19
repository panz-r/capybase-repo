"""M13-1 (S30-52): THE SERIES PLAN — the stack-aware replay arc's
read-only foundation. The artifacts, per the registrations' split
(each with its own section below):

THE SERIESPLAN carries IMMUTABLE facts only — the original topic
stack (the commits, in the FIXED ACTUAL replay order; unsupported
replay-todo forms become UNKNOWN, never flattened into
parent->commit assumptions), per-commit changed files and symbol
diffs, renames recorded in topic history, and the commit-to-commit
dependency trichotomy: DEPENDENT (positive evidence only — shared
changed files, shared symbols, rename links), NO_KNOWN_DEPENDENCY
(extraction found no relationship — NEVER independence: only
positive evidence is authoritative), UNKNOWN (the extraction could
not decide).

THE SERIESPROJECTION carries target-relative material — current-tree
mappings and correspondence evidence — recomputed or freshness-
checked as the rebase advances (earlier candidate choices change the
tree; a future commit's patch-map regions are PROJECTIONS, never
precomputed truth). v1: the shell with the freshness contract; the
correspondence proofs are M13-2's lineage work.

M13-2 (S30-53): THE PERSISTENT CROSS-COMMIT LINEAGE — the authority
chain (LineageEntry + LineageStore) with APPLY/SATISFIED as the
second guard.

M13-3 (S30-54): THE DOWNSTREAM DEPENDENCY MAP — the static per-
position marking of what the remaining series touches.

The M13 consumers (attribution, backward_feed, forecast,
continuity, routing_features) walk this plan's vocabulary and
structures; the orchestrator builds and journals it per stop.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

#: the dependency trichotomy's vocabulary (closed)
DEPENDENT = "DEPENDENT"
NO_KNOWN_DEPENDENCY = "NO_KNOWN_DEPENDENCY"
UNKNOWN = "UNKNOWN"


def _git(repo, *args):
    """RR37-25: the git_backend laws at the module-local twin.

    stdin is consumed (s27-85): `hash-object -t tree --stdin` runs
    UNCONDITIONALLY on every build_series_plan call and HUNG forever on
    a fed stdin — a block is not an exception, so the never-blocks
    wrapper that journals series_recovery_error could not contain it.
    Output is BYTES, decoded errors="replace" at this one seat: strict
    text=True raised UnicodeDecodeError out of the whole build on one
    non-UTF-8 byte in a commit subject, diff path or file content,
    where the design degrades per commit (extraction = UNKNOWN). And
    the invocation runs under plumbing_env() like every git in the
    codebase (RR22-33).
    RR38-84: core.quotepath=false — default quoting wraps a non-ASCII
    path in literal quotes + octal escapes, the row parse keys the
    obligation under that ESCAPED LITERAL, `git show {sha}:{f}` then
    fails on it (the tolerant skip reads "a pure add/delete") while
    extraction stays OK, and the true region reads NO_KNOWN_DOWNSTREAM
    with no unknown flag anywhere — quoting would LIE about the path's
    identity (rewind_replay's own law, the S30-80b probe)."""
    from capybase.lookahead import _git_bounded, plumbing_env
    # RR58-21: the session-kill law (bytes out, the decode below
    # unchanged; an expiry reads as a failed call).
    r = _git_bounded(
        ["git", "-c", "core.quotepath=false", "-C", str(repo), *args],
        cwd=repo, env=plumbing_env())
    return subprocess.CompletedProcess(
        r.args, r.returncode,
        stdout=r.stdout.decode("utf-8", "replace"),
        stderr=r.stderr.decode("utf-8", "replace"))


@dataclass
class CommitFacts:
    """One topic commit's immutable extraction."""

    sha: str
    subject: str = ""
    files: list[str] = field(default_factory=list)
    added_symbols: dict[str, list[str]] = field(default_factory=dict)
    removed_symbols: dict[str, list[str]] = field(default_factory=dict)
    renames: dict[str, str] = field(default_factory=dict)  # old -> new
    deleted: list[str] = field(default_factory=list)  # D rows (M13-3)
    texts: dict[str, str] = field(default_factory=dict)  # new-side contents
    extraction: str = "OK"  # OK | UNKNOWN (any unsupported shape)
    row_status: dict[str, str] = field(default_factory=dict)  # A/M/D/T/R


@dataclass
class DependencyEdge:
    """C_j's dependency on C_i (i earlier in the replay order).
    Positive evidence only; NO_KNOWN_DEPENDENCY never claims
    independence."""

    kind: str
    evidence: list[str] = field(default_factory=list)


@dataclass
class SeriesPlan:
    """The immutable half: the stack, its facts, its dependencies."""

    commits: list[CommitFacts] = field(default_factory=list)
    dependencies: dict[tuple[str, str], DependencyEdge] = field(
        default_factory=dict)  # (later_sha, earlier_sha) -> edge
    replay_order_status: str = "OK"  # OK | UNKNOWN

    def dependency(self, later: str, earlier: str) -> DependencyEdge:
        return self.dependencies.get(
            (later, earlier),
            DependencyEdge(kind=NO_KNOWN_DEPENDENCY))


def _symbol_diff(old_text: str, new_text: str, language):
    """(added, removed) entity names between two file versions —
    the structural adapter's enumeration, best-effort."""
    try:
        from capybase.adapters import structural
        if not structural.is_available(language):
            return None, None
        old = {e.name for e in
               (structural.enumerate_entities(old_text, language) or [])}
        new = {e.name for e in
               (structural.enumerate_entities(new_text, language) or [])}
        return sorted(new - old), sorted(old - new)
    except Exception:  # noqa: BLE001 — best-effort extraction
        return None, None


def _detect_language(path: str) -> str | None:
    # RR14-06: the ONE source of truth — the old hardcoded map knew
    # only python/rust/c-family, so every go/ts/js/java file aborted
    # _symbol_diff (empty symbols_added/removed in the series facts).
    # The shared detector also strips ':line:col' conflict-path tails.
    from capybase.conflict_extractor import detect_language
    return detect_language(path)


#: RR16-36: stems too GENERIC to carry rename-mention evidence — each
#: is a language-standard or ecosystem-ubiquitous filename whose bare
#: word appears in nearly every file of its ecosystem (every Python
#: class has a __init__, every Go project a main, every JS/TS tree an
#: index/types), so a mention of one is not a mention of THE renamed
#: module.
_RESERVED_STEMS = frozenset({
    "__init__", "__main__", "index", "main", "mod", "lib", "types",
    "utils", "common", "base", "test", "tests", "setup", "config",
    "client", "server", "core",
    # RR17-19: the downstream-mention site's ubiquitous words
    "util", "log", "error", "errors",
})


def build_series_plan(repo, base: str, head: str) -> SeriesPlan:
    """Derive the immutable SeriesPlan over the topic range
    base..head (first-parent order — the replay order; an
    unsupported/merge-shaped range marks the order UNKNOWN)."""
    plan = SeriesPlan()
    log = _git(repo, "log", "--first-parent", "--reverse",
               "--format=%H%x00%s", f"{base}..{head}")
    if log.returncode != 0:
        plan.replay_order_status = UNKNOWN
        return plan
    shas = []
    # RR38-84's axis here too: a subject carrying a raw line separator
    # (quotepath does not govern %s) tore the sha\x00subject line under
    # splitlines() and the commit VANISHED from the plan — the
    # physical axis keeps it whole.
    for line in log.stdout.split("\n"):
        if not line or "\x00" not in line:
            continue
        sha, subject = line.split("\x00", 1)
        shas.append(sha)
        plan.commits.append(CommitFacts(sha=sha, subject=subject))
    if not shas:
        plan.replay_order_status = UNKNOWN
        return plan
    # RR20-37: the empty tree is hashed per repo object format — the
    # SHA-1 literal is invalid in a sha256 repo and root-commit diffs
    # aborted. Computed once (hash-object of empty stdin); the SHA-1
    # constant remains the offline fallback.
    _tree_probe = _git(repo, "hash-object", "-t", "tree", "--stdin")
    _EMPTY_TREE = (_tree_probe.stdout.strip()
                   if _tree_probe.returncode == 0
                   and _tree_probe.stdout.strip()
                   else "4b825dc642cb6eb9a060e54bf8d69288fbee4904")
    for cf, sha in zip(plan.commits, shas):
        # RR15-24: a ROOT commit (orphan branch or repo start) has no
        # sha^ — the unconditional parent diff exits 128 and degraded
        # the commit (and every edge touching it) to UNKNOWN. Roots
        # diff against git's canonical empty tree.
        has_parent = _git(repo, "rev-parse", "--verify", "--quiet",
                          f"{sha}^").returncode == 0
        parent_rev = f"{sha}^" if has_parent else _EMPTY_TREE
        # files + renames (rename detection on)
        # RR38-84: -z rows — NUL-terminated paths are NEVER quoted.
        # quotepath=false alone still C-quotes paths carrying '"', '\\'
        # or control characters (the quoted literal keyed the region,
        # its '.py"' tail hid the language, and the read-back never
        # ran), and newline-split rows tore raw \x0b/\x0c/U+2028 paths
        # mid-path (probe: 'a\u2028b.py' keyed as 'a', extraction OK).
        # The one lossy class left is a non-UTF-8 byte: the replace
        # decode marks it with U+FFFD, and that key degrades the commit
        # instead of minting a phantom region.
        ns = _git(repo, "diff", "--name-status", "-z", "-M",
                  parent_rev, sha)
        if ns.returncode != 0:
            cf.extraction = UNKNOWN
            continue
        toks = ns.stdout.split("\0")
        if toks and toks[-1] == "":
            toks.pop()
        t = 0
        while t < len(toks):
            status = toks[t]
            n_paths = 2 if status[:1] in ("R", "C") else 1
            paths = toks[t + 1:t + 1 + n_paths]
            t += 1 + n_paths
            if len(paths) != n_paths or not all(paths) \
                    or any("\ufffd" in x for x in paths):
                cf.extraction = UNKNOWN
                continue
            parts = [status, *paths]
            # RR38-84's reverse gap: the row status travels with the
            # path — the symbol-diff guard below distinguishes an
            # unreadable PARENT blob on a pure add (honest additions —
            # the parent's absence IS the add) from one on an
            # M/T/R row (a content gap — fabricated additions)
            for _pth in paths:
                cf.row_status[_pth] = status
            if len(parts) == 2 and parts[0] in ("A", "M"):
                cf.files.append(parts[1])
            elif len(parts) == 2 and parts[0] == "D":
                # the file stays in `files` (the symbol diff must see
                # the removal), and `deleted` ends its obligation
                cf.files.append(parts[1])
                cf.deleted.append(parts[1])
            elif len(parts) == 3 and parts[0].startswith("R"):
                cf.renames[parts[1]] = parts[2]
                cf.files.append(parts[2])
            elif len(parts) == 2 and parts[0] == "T":
                # RR20-20: a typechange (symlink -> regular file, a
                # submodule flip) IS a content modification of the
                # path — the old else dumped the WHOLE commit's
                # extraction to UNKNOWN, and every dependency edge
                # touching the commit degraded to kind=UNKNOWN (the
                # conservative no-reorder bucket) for one honest row.
                cf.files.append(parts[1])
            else:
                cf.extraction = UNKNOWN
        # symbol diffs per changed file
        rev_renames = {new: old for old, new in cf.renames.items()}
        for f in cf.files:
            lang = _detect_language(f)
            if not lang:
                continue
            # RR-F-36: a renamed file's parent version lives at the
            # PRE-RENAME path — querying {sha}^ at the new path fails
            # (exit 128, empty stdout) and the diff-against-empty marks
            # every symbol in the file as ADDED.
            parent_path = rev_renames.get(f, f)
            if has_parent:
                old = _git(repo, "show", f"{sha}^:{parent_path}")
            else:
                # a root's parent blob is the empty tree: nothing
                old = subprocess.CompletedProcess(args=[], returncode=1,
                                                  stdout="")
            new = _git(repo, "show", f"{sha}:{f}")
            if new.returncode != 0 and old.returncode != 0:
                continue  # a pure add/delete — the rename/file set says it
            if new.returncode != 0 and f not in cf.deleted:
                # the file's NEW blob is unavailable though the row says
                # it exists at this commit (a pruned/partial clone
                # object) — a content gap, never a whole-file removal:
                # diffing the readable parent side against "" recorded
                # every parent symbol as REMOVED (fabricated removal
                # evidence on the exact missing-objects shape the s30
                # doctrine says stays positive evidence at the file
                # level). A DELETED file's new side legitimately reads
                # empty — its removals are honest and ride below.
                continue
            if old.returncode != 0 and cf.row_status.get(f) != "A":
                # the re-review's reverse gap: the NEW blob reads but
                # the PARENT's is missing on an M/T/R row — diffing ""
                # against the new text fabricated every new symbol as
                # ADDED (extraction stamped OK). A pure ADD's missing
                # parent is its definition — its additions are honest
                # and ride below.
                continue
            added, removed = _symbol_diff(
                old.stdout or "", new.stdout or "", lang)
            if added is None:
                cf.extraction = UNKNOWN
                continue
            if added:
                cf.added_symbols[f] = added
            if removed:
                cf.removed_symbols[f] = removed
            if new.returncode == 0:
                cf.texts[f] = new.stdout
    # the dependency trichotomy (positive evidence only)
    for j, later in enumerate(plan.commits):
        for earlier in plan.commits[:j]:
            if UNKNOWN in (later.extraction, earlier.extraction):
                plan.dependencies[(later.sha, earlier.sha)] = \
                    DependencyEdge(kind=UNKNOWN)
                continue
            ev: list[str] = []
            shared_files = sorted(
                set(later.files) & set(earlier.files))
            ev += [f"file:{f}" for f in shared_files]
            # symbol coupling is CROSS-FILE by design (C_j touching a
            # symbol C_i added — anywhere — is dependency evidence);
            # the label names BOTH files honestly (S30-52b: naming
            # only the earlier file misattributed cross-file hits)
            for f_early, syms in earlier.added_symbols.items():
                for f_late in sorted(set(later.files)):
                    later_syms = (later.added_symbols.get(f_late, [])
                                  + later.removed_symbols.get(f_late, []))
                    hit = sorted(set(syms) & set(later_syms))
                    if hit:
                        tag = (f"symbols:{f_early}->{f_late}:"
                               f"{','.join(hit)}")
                        if tag not in ev:
                            ev.append(tag)
            for old, new in earlier.renames.items():
                if new in later.files or any(
                        new in s for s in
                        later.added_symbols.get(new, [])
                        + later.removed_symbols.get(new, [])):
                    ev.append(f"rename:{old}->{new}")
            # a rename link across commits: later touches the OLD name
            for old in earlier.renames:
                if old in later.files:
                    ev.append(f"rename-old:{old}")
            # RR20-19: the MIRROR direction — LATER renamed a path
            # EARLIER touched. The old code checked only
            # earlier.renames, so (modify P; rename P->Q) shared no
            # file (Q != P) and no rename of the earlier commit
            # existed: the edit that MOTIVATED the rename read as
            # NO_KNOWN_DEPENDENCY, and reordering split them into a
            # guaranteed conflict.
            for old, new in later.renames.items():
                if old in earlier.files:
                    ev.append(f"rename-pre:{old}->{new}")
            # ...or MENTIONS the NEW name in its diff content (the
            # import/use of the renamed module — C5's `from a2 import`)
            for old, new_name in earlier.renames.items():
                stem = new_name.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                # RR16-36: a GENERIC stem is not a module mention.
                # __init__/index/main/mod/lib/... appear in nearly
                # every file of their ecosystem (every Python class
                # carries __init__, every Go project main) — one
                # __init__.py move synthesized a rename-mention
                # DEPENDENT edge onto every later commit in the
                # series, densifying the dependency graph and
                # sending backtracking down impossible origins.
                if len(stem) < 2 or stem.lower() in _RESERVED_STEMS:
                    continue
                pat = re.compile(rf"\b{re.escape(stem)}\b")
                for f, text in later.texts.items():
                    if f == new_name:
                        continue  # the renamed file itself — counted above
                    if pat.search(text):
                        ev.append(f"rename-mention:{old}->{new_name}"
                                  f" in {f}")
                        break
            plan.dependencies[(later.sha, earlier.sha)] = (
                DependencyEdge(
                    kind=DEPENDENT if ev else NO_KNOWN_DEPENDENCY,
                    evidence=ev))
    return plan


@dataclass
class SeriesProjection:
    """The target-relative half (M13-2 fills the lineage): mappings
    and correspondence evidence tied to CURRENT tree OIDs —
    recomputed or freshness-checked as the rebase advances. A stale
    projection never carries mapping authority (the registration's
    law: future patch-map regions are PROJECTIONS, never
    precomputed truth)."""

    plan_shas: list[str] = field(default_factory=list)
    tree_oid: str = ""            # the freshness anchor
    regions: dict = field(default_factory=dict)  # projections only

    def fresh(self, tree_oid: str) -> bool:
        """The projection is fresh iff the tree anchor is unchanged
        (any earlier candidate choice invalidates it)."""
        return bool(tree_oid) and tree_oid == self.tree_oid


# ---------------------------------------------------------------------------
# M13-2 (S30-53): PERSISTENT CROSS-COMMIT LINEAGE — SEED ONLY. The
# authority chain: HISTORICAL LINEAGE -> MAPPING CANDIDATE ->
# CURRENT-TREE CORRESPONDENCE PROOF (tied to the current tree OID and
# region/entity fingerprints) -> TRANSPORT ELIGIBILITY — with
# APPLY/SATISFIED as the SECOND guard: a stale mapping could point at
# a coincidentally matching preimage, so the eligibility gate alone
# can NEVER make stale lineage safe. A stale entry never itself
# increases mapping authority; tree changes invalidate -> recompute.
# Nothing consumes this yet (the seed).
# ---------------------------------------------------------------------------

#: the authority states (the chain's honest vocabulary)
AUTHORITATIVE = "AUTHORITATIVE"      # lineage + fresh proof + eligible
CANDIDATE_ONLY = "CANDIDATE_ONLY"    # lineage recorded, unproven
STALE = "STALE"                      # the tree moved — recompute


@dataclass
class LineageEntry:
    """One (file, entity) region's cross-commit lineage.

    The entry is keyed by the path AT RECORD TIME: when the plan
    reports a rename the consumer re-records under the new path (the
    old entry degrades to candidate — prove() never guesses paths).
    transport_eligible is the AUDIT RECORD of the last eligibility
    determination only — safe_to_apply never consults it (the live
    eligibility parameter is the guard); the field cannot smuggle
    authority."""

    file: str
    entity: str
    origin_sha: str              # the topic commit that last touched it
    origin_fingerprint: str      # the region content hash AT origin
    mapping: "tuple[str, tuple[int, int]] | None" = None  # candidate
    proof_tree_oid: str = ""     # the tree the proof was taken against
    proven_span: "tuple[int, int] | None" = None
    transport_eligible: "bool | None" = None  # audit record — never the guard

    def fresh_at(self, tree_oid: str) -> bool:
        return bool(tree_oid) and tree_oid == self.proof_tree_oid


class LineageStore:
    """The persistent lineage — record, prove, invalidate, reuse. The
    finder (locating an entity in a tree text and returning its span
    + fingerprint) is INJECTED: the store never touches the tree
    itself, so the proof is always the caller's current-tree
    evidence."""

    def __init__(self):
        self._entries: dict[tuple[str, str], LineageEntry] = {}

    def record(self, file: str, entity: str, origin_sha: str,
               origin_fingerprint: str) -> LineageEntry:
        key = (file, entity)
        ent = self._entries.get(key)
        if ent is None:
            ent = LineageEntry(
                file=file, entity=entity, origin_sha=origin_sha,
                origin_fingerprint=origin_fingerprint)
            self._entries[key] = ent
            return ent
        if origin_sha != ent.origin_sha:
            # history ADVANCED: a later topic commit touched this
            # region (the expected replay pattern). The origin moves
            # with it and any live proof is VOID — it described the
            # old origin's region content; region identity must be
            # re-taken against the new origin fingerprint.
            ent.origin_sha = origin_sha
            ent.origin_fingerprint = origin_fingerprint
            ent.proven_span = None
            ent.proof_tree_oid = ""
        # the same origin re-recorded is idempotent — the fingerprint
        # AT origin is immutable (a differing fingerprint for the same
        # sha is a caller contradiction; the first recording stands)
        return ent

    def get(self, file: str, entity: str) -> LineageEntry | None:
        return self._entries.get((file, entity))

    def entries(self) -> tuple:
        """The recorded entries (a read-only snapshot — M13-8's
        lineage_strength reads it; mutation goes through record)."""
        return tuple(self._entries.values())

    def prove(self, entry: LineageEntry, tree_oid: str, finder):
        """Take the correspondence proof against the CURRENT tree:
        the finder returns (span, fingerprint) for the entity in the
        current tree text, or None. The proof holds iff the CURRENT
        fingerprint matches the ORIGIN's (region identity) — and it
        is tied to this tree OID. A coincidental preimage match at a
        LATER tree never resurrects an earlier proof. A proof without
        a tree anchor is refused outright (False, nothing mutated):
        an empty tree_oid must never silently destroy a live proof
        taken against a real tree."""
        if not tree_oid:
            return False
        found = finder(entry.file, entry.entity)
        if found is None:
            entry.proven_span = None
            entry.proof_tree_oid = ""
            return False
        span, fingerprint = found
        entry.mapping = (entry.file, span)
        if fingerprint == entry.origin_fingerprint:
            entry.proof_tree_oid = tree_oid
            entry.proven_span = span
            return True
        # the region identity FAILED at this tree: any earlier proof
        # is void — the entry is a mere mapping candidate (S30-53:
        # a coincidentally-matching name never re-proves)
        entry.proven_span = None
        entry.proof_tree_oid = ""
        return False

    def authority(self, entry: LineageEntry, tree_oid: str) -> str:
        if entry.proven_span is None or not entry.proof_tree_oid:
            return CANDIDATE_ONLY   # no live proof anywhere
        if not entry.fresh_at(tree_oid):
            return STALE            # was proven; the tree moved
        return AUTHORITATIVE

    def safe_to_apply(self, entry: LineageEntry, tree_oid: str,
                      eligibility: "bool | None") -> bool:
        """THE SECOND GUARD (the law): APPLY/SATISFIED requires BOTH
        the fresh correspondence proof AND the transport eligibility
        — a passing eligibility gate alone can NEVER make stale (or
        unproven) lineage safe."""
        if eligibility is not True:
            return False
        return self.authority(entry, tree_oid) == AUTHORITATIVE


# ---------------------------------------------------------------------------
# M13-3 (S30-54): THE DOWNSTREAM DEPENDENCY MAP — static, per replay
# position, useful WITHOUT lookahead: which obligations the series has
# accumulated through C_i (files kept, symbols introduced and not yet
# removed — deletions end obligations, renames move them) are touched
# by the REMAINING commits C_{i+1}..C_n. All evidence is ORIGINAL-
# SERIES (pre-candidate by construction — M13-8's phase law: these
# are later_commit_touches_topic_* features, never candidate-tree
# mappings). The evidence vocabulary rides the trichotomy: a touch
# found is positive evidence (SENSITIVE); absence of evidence is
# NO_KNOWN_DOWNSTREAM (never "safe" — only that extraction found
# nothing); an extraction gap anywhere makes untouched regions
# UNKNOWN (never silently untouched). M13-7 consumes this as a
# RANKING PREFERENCE (do not gratuitously destroy the continuity a
# demonstrably dependent later change needs) — the kinds carry
# strength for M13-4 to weigh (a common-stem mention is weak).
# ---------------------------------------------------------------------------

#: the downstream marking vocabulary (closed; mirrors the trichotomy)
SENSITIVE = "SENSITIVE"                      # positive evidence exists
NO_KNOWN_DOWNSTREAM = "NO_KNOWN_DOWNSTREAM"  # never claims safety


def file_region(path: str) -> str:
    """The obligation region key for a file."""
    return f"file:{path}"


def symbol_region(path: str, name: str) -> str:
    """The obligation region key for a symbol in a file."""
    return f"sym:{path}::{name}"


@dataclass
class DownstreamTouch:
    """One later commit's touch on a current obligation region."""

    later_sha: str
    kind: str      # file | symbols | rename | mention (closed)
    evidence: str  # the DependencyEdge label vocabulary


@dataclass
class DownstreamMap:
    """The obligations at one replay position, marked downstream."""

    commit_sha: str                 # C_i — the replay position's commit
    regions: list[str]              # the accumulated obligation keys
    touches: dict[str, list[DownstreamTouch]]  # region -> later touches
    unknown_later: list[str]        # extraction-UNKNOWN later shas
    accumulation: str = "OK"        # OK | UNKNOWN (the obligation set
                                    # itself is a lower bound)

    def sensitivity(self, region: str) -> str:
        """SENSITIVE (positive evidence) | NO_KNOWN_DOWNSTREAM (the
        remaining commits show no touch — never a safety claim) |
        UNKNOWN (an extraction gap could hide a touch). A region
        outside `regions` is not tracked — the map makes no claim
        about it (check membership first when the distinction
        matters)."""
        if self.touches.get(region):
            return SENSITIVE
        if self.unknown_later or self.accumulation == UNKNOWN:
            return UNKNOWN
        return NO_KNOWN_DOWNSTREAM


def build_downstream_map(plan: SeriesPlan, i: int) -> DownstreamMap:
    """Build the downstream map at replay position i (0-based index
    into plan.commits): accumulate the obligations through C_i, then
    mark each with the later commits that touch it. File touches
    PROPAGATE to the file's symbol regions (a later body edit of
    foo needs a.py's structure — the registration's "modifies"
    shape); a pure CALL adds no symbols, so mentions in the later
    diff content are their own evidence kind. Static plan facts
    only — no tree access, no simulation (M13-5 is the dynamic
    complement)."""
    if not 0 <= i < len(plan.commits):
        raise ValueError(
            f"replay position {i} outside the series "
            f"(0..{len(plan.commits) - 1})")
    files_obl: set = set()
    syms_obl: dict = {}
    accumulation = "OK"
    for cf in plan.commits[:i + 1]:
        if cf.extraction == UNKNOWN:
            # an UNKNOWN commit may carry PARTIAL rows — the set is a
            # lower bound; NO_KNOWN_DOWNSTREAM is unsound past it
            accumulation = UNKNOWN
        for old, new in cf.renames.items():
            files_obl.discard(old)
            files_obl.add(new)
            moved = syms_obl.pop(old, set())
            if moved:
                syms_obl.setdefault(new, set()).update(moved)
        for f in cf.files:
            if f not in cf.deleted:
                files_obl.add(f)
        for f in cf.deleted:
            files_obl.discard(f)
            syms_obl.pop(f, None)
        for f, names in cf.added_symbols.items():
            syms_obl.setdefault(f, set()).update(names)
        for f, names in cf.removed_symbols.items():
            held = syms_obl.get(f)
            if held:
                held.difference_update(names)
    touches: dict = {}
    seen: set = set()
    unknown_later: list[str] = []

    def _touch(region, sha, kind, evidence):
        if (region, sha, evidence) in seen:
            return
        seen.add((region, sha, evidence))
        touches.setdefault(region, []).append(
            DownstreamTouch(later_sha=sha, kind=kind, evidence=evidence))

    # RR24-47: obligation files MOVE through downstream renames —
    # the walk tracks each obligation's CURRENT path (the alias)
    # while regions stay keyed by the CANONICAL name the obligation
    # was created under (the sensitivity queries ask by that name).
    # The old static intersection let a post-rename edit of the new
    # path read as NO_KNOWN_DOWNSTREAM.
    path_aliases = {f: f for f in files_obl}   # canonical -> current
    for cj in plan.commits[i + 1:]:
        if cj.extraction == UNKNOWN:
            unknown_later.append(cj.sha)
            continue
        current_to_orig: dict[str, list[str]] = {}
        for orig, cur in path_aliases.items():
            current_to_orig.setdefault(cur, []).append(orig)
        # file touches (+ propagation: the file's symbol regions ride
        # any later edit of the containing file — matched by the
        # file's CURRENT path, recorded under the canonical name)
        for f_cur in sorted(set(cj.files)):
            for orig in current_to_orig.get(f_cur, ()):
                _touch(file_region(orig), cj.sha, "file",
                       f"file:{orig}")
                for n in sorted(syms_obl.get(orig, ())):
                    _touch(symbol_region(orig, n), cj.sha, "file",
                           f"file:{orig}")
        # a later rename takes an obligation file away (old side) or
        # lands on one (new side) — its symbols ride the move; the
        # alias follows the move, so CHAINED renames (old->mid by
        # C_j, mid->new by C_{j+1}) keep tracking the same
        # obligation
        for old, new in cj.renames.items():
            ev = f"rename:{old}->{new}"
            for orig, cur in list(path_aliases.items()):
                if cur == old:
                    _touch(file_region(orig), cj.sha, "rename", ev)
                    for n in sorted(syms_obl.get(orig, ())):
                        _touch(symbol_region(orig, n), cj.sha,
                               "rename", ev)
                    path_aliases[orig] = new
            if new in files_obl and new != old:
                _touch(file_region(new), cj.sha, "rename", ev)
        # RR38-101: the exclusion snapshot must reflect THIS commit's
        # rename walk — path_aliases moved above (old->new), and the
        # stale pre-walk snapshot let the renamed file's own body
        # (under its CURRENT path) mint 'mention' touches on its own
        # regions at the renaming commit itself: RR33-26's disease,
        # re-armed for exactly that commit. The file-touch block
        # above ran on the pre-walk map by design (a rename row's
        # touch is the RENAME evidence below, not a file edit).
        current_to_orig = {}
        for orig, cur in path_aliases.items():
            current_to_orig.setdefault(cur, []).append(orig)
        # symbol-name coupling (cross-file by design; the label names
        # BOTH files honestly — the S30-52b law)
        for f_obl in sorted(syms_obl):
            for f_j in sorted(set(cj.files)):
                pair = sorted(syms_obl[f_obl] & (
                    set(cj.added_symbols.get(f_j, []))
                    | set(cj.removed_symbols.get(f_j, []))))
                if pair:
                    ev = f"symbols:{f_obl}->{f_j}:{','.join(pair)}"
                    for n in pair:
                        _touch(symbol_region(f_obl, n), cj.sha,
                               "symbols", ev)
        # mentions in the later diff content: a pure CALL (or import)
        # of an obligation entity adds no symbols — the plan's texts
        # are the evidence. The containing file is excluded (its own
        # definitions mention themselves trivially).
        for f_obl in sorted(syms_obl):
            for n in sorted(syms_obl[f_obl]):
                if len(n) < 2:
                    continue
                # RR18-53: lookaround boundaries — \b demands a word
                # char adjacency, so a punctuation-TERMINATED symbol
                # (C++ free-function operator overloads: operator*,
                # operator[], operator==) followed by '(' or ';' in
                # real code NEVER matched (probe: m.operator*(m) was
                # invisible — the operator read NO_KNOWN_DOWNSTREAM
                # while a later commit called it). The lookarounds
                # keep the identifier guards (MyTensor/xoperator
                # never match) and admit the punctuation tails.
                pat = re.compile(
                    rf"(?<!\w){re.escape(n)}(?!\w)")
                for f_j, text in sorted(cj.texts.items()):
                    # RR33-26: the exclusion guard must know the
                    # ALIAS — after a downstream rename old->new the
                    # file's own body (under its CURRENT path) minted
                    # 'mention' touches on its own regions, exactly
                    # the false-dependency densification RR17-19
                    # documents.
                    if f_j == f_obl or f_obl in current_to_orig.get(
                            f_j, ()):
                        continue
                    if pat.search(text):
                        _touch(symbol_region(f_obl, n), cj.sha,
                               "mention", f"mention:{n} in {f_j}")
        # module-stem mentions (an import of the obligation's module) —
        # WEAK evidence (common stems match anything); M13-4 weighs it
        # RR17-19 (RR16-36's law at this site, refined): a GENERIC stem
        # in PROSE is not a module mention — 'types'/'log'/'error'
        # appear in nearly every file's comments and annotations, and
        # each match minted a "mention" edge: the downstream map
        # densified quadratically with false dependencies. But a
        # generic stem in an IMPORT LINE is evidence by construction
        # ('import util' IS a module reference — M13-4's designed case),
        # so the reserved stems are gated to import lines, not silenced.
        for f_obl in sorted(files_obl):
            stem = f_obl.rsplit("/", 1)[-1].rsplit(".", 1)[0]
            if len(stem) < 2:
                continue
            reserved = stem.lower() in _RESERVED_STEMS
            pat = re.compile(rf"\b{re.escape(stem)}\b")
            for f_j, text in sorted(cj.texts.items()):
                # RR33-26: the alias-aware exclusion (see the symbol
                # scan above) — the renamed file's own body is not a
                # foreign module mention of itself.
                if f_j == f_obl or f_obl in current_to_orig.get(
                        f_j, ()):
                    continue
                if reserved:
                    hit = any(
                        ln.lstrip().startswith(("import ", "from "))
                        and pat.search(ln)
                        for ln in text.splitlines())
                else:
                    hit = bool(pat.search(text))
                if hit:
                    _touch(file_region(f_obl), cj.sha, "mention",
                           f"mention:{stem} in {f_j}")
    regions = sorted(
        [file_region(f) for f in files_obl]
        + [symbol_region(f, n) for f, ns in syms_obl.items() for n in ns])
    return DownstreamMap(
        commit_sha=plan.commits[i].sha, regions=regions, touches=touches,
        unknown_later=unknown_later, accumulation=accumulation)
