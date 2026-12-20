"""Branch final-intent summaries — the source branch's net effect per file.

A safer alternative to dumping a giant diff into the prompt: summarize, per file
the source branch touched, WHAT the branch ultimately did — which symbols it
changed across which commits, and the final state of each (renamed/added/
removed/modified). This is structural (no LLM), derived from the source commits'
patches + the existing signature/region machinery.

Example output (the rendered block, capped to fit the prompt budget):

    Branch final intent for src/config.py:
    - parse_config: changed in commits 3, 7, 8
    - final branch adds env override behavior

The summary is computed once per rebase (alongside the history plan) and cached
on the orchestrator. It's trimmed last (after load-bearing sections) when the
prompt budget is tight.

Pure: :func:`build_branch_intent` takes a RebasePlan + a patches mapping and
returns a :class:`BranchIntent` (per-file summaries). The orchestrator fetches
the patches via ``git.commit_patch``; this function just analyzes them.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from capybase.history import RebasePlan, ReplayCommit

#: Cap the number of files summarized (keeps the prompt block small; the
#: conflicts capybase is actively resolving are the signal, not the whole diff).
_MAX_FILES = 6
#: Cap the number of symbols per file (top symbols by commit count).
_MAX_SYMBOLS_PER_FILE = 5

_IDENT = r"[A-Za-z_][A-Za-z0-9_]*"
#: RR23-21: the visibility/qualifier prefixes, shared by every
#: definition regex below — Rust's SCOPED pub (pub(crate),
#: pub(super), pub(in crate::x)) carries its parens; TypeScript/
#: JavaScript's export and export default qualify nearly every
#: public symbol. One group, four consumers (a copy per regex
#: would drift).
_PREFIX = r"(?:(?:pub(?:\s*\([^)]*\))?|async|export(?:\s+default)?)\s+)*"
#: RR23-21: the keyword family — `function` (TS/JS: the blueprint's
#: own first PoC line `export function f()` still missed without
#: it — `func` cannot match `function`, no \s+ follows the `func`
#: inside it) and the interface/type definition forms join the
#: RR16-04 set. ONE TUPLE, the "is this a definition" family the
#: other readers import (future obligations' self-definition scan,
#: change accounting's item-head check), with per-module additions
#: where a site means something narrower — a second spelling per
#: module drifted (the future-obligations copy missed interface/
#: type/function/func, so a future commit's own ``interface Repo {``
#: read as an external dependency and over-derived survival
#: obligations).
_DEF_KEYWORDS: tuple[str, ...] = (
    "fn", "function", "func", "def", "struct", "enum", "trait",
    "class", "const", "static", "interface", "type",
)
_KEYWORDS = "|".join(_DEF_KEYWORDS)
#: The C-family TYPE that stands between the definition keyword and the
#: defined name. For ``def``/``fn``/``func``/``function`` the token after
#: the keyword IS the name; the ``static``/``const`` keywords were added
#: for ``static void foo(void)`` and ``const int x = 5;``, and there the
#: token after the keyword is the type — the intent block named ``void``
#: where the function belonged, and never named the function. A RUN, so
#: ``unsigned long long`` reads whole; the tagged forms (``struct
#: config *``), typedef'd names and the pointer decorations a type
#: carries ride it. Python, Go, Rust and TypeScript put the name right
#: after the keyword and read as before: the run backs off where no
#: name follows it, and a ``_t`` name is a type only where a defined
#: name follows.
_TYPE_WORDS = (
    r"(?:(?:unsigned|signed|long|short|int|char|void|float|double|bool|"
    r"auto|const|constexpr|volatile|inline|extern|static"
    r"|(?:struct|enum|union|class)(?:\s+" + _IDENT + r")?"
    r"|" + _IDENT + r"_t(?=\s+[*&\s]*" + _IDENT + r"\s*[(=\[;,)])"
    r")\s+)*[*&\s]*")
# Added/removed definition lines.
# RR16-04: Go func + const/static join the family (the keyword family
# already carried const|static — the ADD/REM pair lagged).
_ADD_DEF_RE = re.compile(
    r"^\+\s*" + _PREFIX + r"(?:" + _KEYWORDS + r")\s+"
    + _TYPE_WORDS + r"(" + _IDENT + r")")
_REM_DEF_RE = re.compile(
    r"^-\s*" + _PREFIX + r"(?:" + _KEYWORDS + r")\s+"
    + _TYPE_WORDS + r"(" + _IDENT + r")")
#: RR18-21: git stamps each hunk header with the ENCLOSING
#: definition's head (the @@ tail context) — a body-only edit
#: (no def-line change) still names its function here, so the
#: file never vanishes from the intent over pure bug-fix branches.
_HUNK_CTX_RE = re.compile(
    r"^@@.*?@@\s*" + _PREFIX +
    r"(?:" + _KEYWORDS + r")\s+" + _TYPE_WORDS + r"(" + _IDENT + r")")


@dataclass(frozen=True)
class FileIntent:
    """The branch's net effect on one file."""

    path: str
    #: Symbols changed (added/modified/removed) keyed by name → set of 1-based
    #: commit positions that touched them.
    symbols_changed: dict[str, set[int]] = field(default_factory=dict)
    #: Symbols the branch ADDED (introduced in some commit, present at the tip).
    added: set[str] = field(default_factory=set)
    #: Symbols the branch REMOVED (deleted across the branch net).
    removed: set[str] = field(default_factory=set)
    #: 1-based positions of commits that touched this file.
    commit_positions: list[int] = field(default_factory=list)

    def render(self) -> str:
        """One file's summary as prompt lines (no header)."""
        lines: list[str] = []
        # Symbols changed, most-touched first.
        ranked = sorted(
            self.symbols_changed.items(),
            key=lambda kv: (-len(kv[1]), kv[0]),
        )
        for name, positions in ranked[:_MAX_SYMBOLS_PER_FILE]:
            pos_str = ", ".join(str(p) for p in sorted(positions))
            # 'removed' wins over 'added' (last state at the tip), else 'changed'.
            if name in self.removed:
                tag = "removed"
            elif name in self.added:
                tag = "added"
            else:
                tag = "changed"
            lines.append(f"  - {name}: {tag} in commit(s) {pos_str}")
        return "\n".join(lines)


@dataclass(frozen=True)
class BranchIntent:
    """The source branch's net effect, per file."""

    files: list[FileIntent] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not self.files

    def render_block(self) -> str:
        """The full prompt block. Empty when no files/no changes."""
        if self.empty:
            return ""
        lines = ["Branch final intent (net effect of the source branch):"]
        for f in self.files[:_MAX_FILES]:
            body = f.render()
            if not body:
                continue
            lines.append(f"{f.path}:")
            lines.append(body)
        return "\n".join(lines)


def _parse_file_patch(patch: bytes) -> tuple[set[str], set[str], set[str]]:
    """Return (added_def_names, removed_def_names, hunk_contexts) from a
    single file's patch."""
    # RR20-01: the arity must match the happy path's 3-tuple on EVERY
    # exit — the old 2-tuple early return crashed the caller's unpack
    # (through the advisory except it would have zeroed the WHOLE
    # BranchIntent). Today unreachable via _split_patch_by_file (its
    # own empty-patch guard never yields), but the function is a
    # module-level seam: any route handing it b"" must get the same
    # shape the signature promises.
    if not patch:
        return set(), set(), set()
    text = patch.decode("utf-8", errors="replace")
    added: set[str] = set()
    removed: set[str] = set()
    # RR18-21: hunk-header contexts — body-only edits changed no
    # definition line, and with symbols empty the FILE vanished
    # from the branch intent entirely (a pure bug-fix branch
    # rendered no intent block at all)
    contexts: set[str] = set()
    for line in text.split("\n"):
        m = _HUNK_CTX_RE.match(line)
        if m:
            contexts.add(m.group(1))
        m = _ADD_DEF_RE.match(line)
        if m:
            added.add(m.group(1))
            continue
        m = _REM_DEF_RE.match(line)
        if m:
            removed.add(m.group(1))
    return added, removed, contexts


def build_branch_intent(
    plan: "RebasePlan | None",
    patches: "dict[str, bytes]",
) -> BranchIntent:
    """Summarize the source branch's net effect per file.

    Args:
        plan: the RebasePlan (its source_commits drive the analysis). None → empty.
        patches: mapping from commit OID → its (possibly multi-file) patch bytes.
            The caller fetches these via git.commit_patch; passing them in keeps
            this function pure + testable.

    The patches are multi-file (a commit may touch several files); we split them
    by the ``diff --git`` headers to attribute changes per path. Returns a
    :class:`BranchIntent` with one :class:`FileIntent` per touched file, the
    files sorted by total symbol changes (most-changed first). Never raises.
    """
    if plan is None or not plan.source_commits:
        return BranchIntent()
    try:
        # file_path → FileIntent (mutable accumulator; frozen at the end).
        files: dict[str, dict] = {}
        for pos, commit in enumerate(plan.source_commits, start=1):
            patch = patches.get(commit.oid) or b""
            for fpath, fpatch in _split_patch_by_file(patch, commit):
                bucket = files.setdefault(
                    fpath,
                    {"symbols": {}, "added": set(), "removed": set(),
                     "positions": []},
                )
                bucket["positions"].append(pos)
                added, removed, contexts = _parse_file_patch(fpatch)
                for name in added | removed | contexts:
                    bucket["symbols"].setdefault(name, set()).add(pos)
                # RR18-19/20: a name BOTH added and removed in the SAME
                # commit is a SIGNATURE MODIFICATION — the function
                # still exists; it lands in neither net set and the
                # renderer's own 'changed' tag names it. The old
                # removed-loop ran after the added-loop and the
                # modification read as a REMOVAL — the prompt then
                # told the model the branch deleted the function,
                # and it obligingly deleted every call site.
                modified = added & removed
                net_added = added - modified
                net_removed = removed - modified
                # RR20-02: NET against the BASE, with the tip's view
                # resolving interleavings — a name added earlier and
                # removed now (or removed earlier and restored now)
                # neither vanishes from nor enters the base's view:
                # net zero, so it cancels out of BOTH sets and the
                # renderer's 'changed' tag names it honestly. The old
                # code filed add-then-remove as 'removed' — a symbol
                # the base NEVER had, claimed in the prompt as a base
                # deletion — and the mirror leg filed
                # remove-then-restore as 'added'.
                for name in net_added:
                    if name in bucket["removed"]:
                        bucket["removed"].discard(name)  # restored: net zero
                        continue
                    bucket["added"].add(name)
                for name in net_removed:
                    if name in bucket["added"]:
                        bucket["added"].discard(name)   # ephemeral: net zero
                        continue
                    bucket["removed"].add(name)
        # Freeze into FileIntent, sort by total symbol-change count desc.
        file_intents: list[FileIntent] = []
        for fpath, b in files.items():
            if not b["symbols"]:
                continue
            file_intents.append(FileIntent(
                path=fpath,
                symbols_changed={k: set(v) for k, v in b["symbols"].items()},
                added=set(b["added"]),
                removed=set(b["removed"]),
                commit_positions=sorted(set(b["positions"])),
            ))
        file_intents.sort(
            key=lambda f: (-sum(len(p) for p in f.symbols_changed.values()), f.path)
        )
        return BranchIntent(files=file_intents)
    except Exception:  # noqa: BLE001 - advisory
        return BranchIntent()


#: The ``diff --git`` header law — ONE spelling for every reader, so a
#: leg added here is added everywhere (the segmenter's split and
#: future_obligations' config probe import this constant).
#: RR-N-57: git QUOTES any path containing spaces/tabs/quotes/
#: backslashes/non-ASCII — ``diff --git "a/my file.py" "b/my file.py"``
#: — and the old bare-prefix regex never matched them: an all-quoted
#: commit hit the whole-patch-to-every-file fallback, and a mixed
#: commit folded the quoted section into the PRECEDING file's
#: segment. The optional quotes tolerate both forms (the captured
#: path may carry git's ESCAPED specials — unescaping is beyond a
#: header regex; boundary recognition is exact).
#: RR20-51: the quoted and unquoted forms are DISTINCT
#: alternatives — the old optional-quotes-with-non-greedy split
#: an unquoted path containing " b/" at the IN-path's own " b/"
#: ('a/app b/c.py b/app b/c.py' read old='app', new='c.py b/...');
#: the unquoted leg is GREEDY to the LAST " b/" (the true
#: separator between the two identical path copies).
#: RR52-13: an earlier comment claimed mixed quoted/unquoted
#: patches "no longer match and fall to the whole-patch fallback"
#: — probed FALSE (each header matches its OWN alternation leg:
#: quoted via qa/qb, identical-unquoted via ua, distinct-unquoted
#: via ra/rb; a mixed patch splits per-header, correctly). The
#: whole-patch fallback serves only the genuinely unmatchable
#: residue (no header form matches), which is the better law.
_DIFF_GIT_HEADER_RE = re.compile(
    r'^diff --git (?:"a/(?P<qa>.+?)" "b/(?P<qb>.+?)"'
    r'|a/(?P<ua>.+) b/(?P=ua)'
    r'|a/(?P<ra>.+) b/(?P<rb>.+))$',
    re.MULTILINE)


def _split_patch_by_file(patch: bytes, commit: "ReplayCommit"):
    """Yield (file_path, sub_patch_bytes) for each file in a multi-file patch.

    A commit patch is one or more ``diff --git a/PATH b/PATH`` sections. We split
    on those headers and attribute each section to its path. When the patch has
    no ``diff --git`` header (older git or a single-file format), we attribute
    the whole patch to each touched file (best-effort). Yields (path, bytes).
    """
    if not patch:
        return
    text = patch.decode("utf-8", errors="replace")
    # Find all ``diff --git a/PATH b/PATH`` headers — the module's
    # header law above (its quoting/greedy laws ride the constant).
    matches = list(_DIFF_GIT_HEADER_RE.finditer(text))
    if not matches:
        # No headers: attribute the whole patch to each touched file.
        for fpath in commit.touched_files:
            yield fpath, patch
        return
    for i, m in enumerate(matches):
        start = m.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        section = text[start:end].encode("utf-8")
        # The destination path (b/PATH) is the post-commit name.
        # RR16-04: a DELETED file's destination is /dev/null — group(1)
        # (the pre-delete path) is the file's name; the old unconditional
        # group(2) collapsed every deletion in the branch into one bogus
        # "dev/null" bucket.
        fpath = (m.group("qb") or m.group("rb") or m.group("ua"))
        if fpath in ("dev/null", "/dev/null"):
            fpath = (m.group("qa") or m.group("ra") or m.group("ua"))
        yield fpath, section
