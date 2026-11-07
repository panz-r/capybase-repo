"""M12-7 slice 1 (S30-107): THE REPO-WIDE MEMBER LOOKUP — the
multi-file rung's evidence layer. The S30-106b census measured
the territory: 13 corpus cases where the oracle's resolution
references a member NEITHER conflict side carries — and the
member verifiably lives in OTHER repo files (duckdb's
GetParseResult across 12 TUs, sqlite's HasRowid across 26). This
seat LOCATES that member at the replay position: the
word-matched files, each classified by ROLE (a definition shape
vs a mere use), the conflict file itself excluded (its failure
to carry the member is the premise), the scan bounded and the
cap counted.

THE NO-MATCH OUTCOME IS THE INVENTED DETECTOR: a symbol
word-matching NOWHERE at the position (libuv's
dynamically-resolved pointers, the generated getters) is the
S30-106b HUMAN-INVENTED class — no repo-derived plan can repair
it; the lookup says so by its honest empty, never a guess.

READ-ONLY: greps at a commit, no worktree touch, no mutation —
the cross-file EDIT plan (slice 2) is the acting consumer.

THE DEFINITION SHAPES (closed v1 set, per-language heuristics;
anything else word-matching is a USE): the type declarations
(class/struct/enum/union), the C++ out-of-line definitions
(SYM::), the Python def, the Rust fn, the typedef family, the
preprocessor #define, and the extern declaration. A call shape
is deliberately NOT a definition — a call site is the strongest
USE there is. THE v1 OVER-INCLUSION CLASS (the S30-107b review,
probe-verified): `SYM::` matches ANY qualified reference — a
member-function definition in the type's own header (right
venue, loose line-shape: prusaslicer's cbegin) AND a qualified
USE in an unrelated file read definition alike. The direction
is deliberately conservative for slice 1 (a false
definition-site points at a file that at least REFERENCES the
member); the slice-2 precision owns the tightening.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field

from capybase.brace_utils import _mask_strings_and_comments
from capybase.lookahead import plumbing_env

#: the site roles (closed)
ROLE_DEFINITION = "definition"
ROLE_USE = "use"
ROLE_CONFLICT_FILE = "conflict_file"   # excluded from the sites;
#                                      # counted in the location

#: the per-file classification bound: the first N matching lines
#: examined (a file whose definition sits behind more uses than
#: this reads use-only — the honest bound, counted nowhere
#: because the ROLE is per-file, not per-line). 12 since S30-108:
#: the tikv probe measured the rust def behind 6+ call lines
_LINES_PER_FILE = 12

#: the statement keywords that DISQUALIFY the word before SYM(
#: from being a return type (the declarator shape's guard)
_STMT_KEYWORDS = frozenset({
    "return", "case", "else", "throw", "delete", "await",
    "yield", "goto", "new", "sizeof", "if", "while", "for",
    "switch", "do", "and", "or", "not", "in", "as", "is",
})

#: the definition-shape heuristics (closed; {sym} substituted
#: with the escaped symbol). The S30-108 v2: the `::` shape
#: TIGHTENED to line-start (an out-of-line definition begins the
#: line — `return W::f()` no longer reads definition), the
#: ALIASES added (using/type), and the DECLARATOR is a function
#: (the template-`>` and enum-variant rules below)
_DEF_SHAPES = (
    r"\b(class|struct|enum|union)\s+{sym}\b",
    # the C++ out-of-line definition is _out_of_line (the
    # S30-108b function with the ;-terminator rule)
    r"\bdef\s+{sym}\b",                   # python
    r"\bfn\s+{sym}\b",                    # rust
    r"\btypedef\s+\w[\w\s\*]*\b{sym}\b",
    r"#\s*define\s+{sym}\b",
    r"\bextern\s+[\w\s\*]+\b{sym}\b",
    r"\busing\s+{sym}\s*=",               # the C++ alias
    r"\btype\s+{sym}\b",                  # rust/go alias
)


def _variant_shape(stripped: str, symbol: str) -> bool:
    """S30-116b: THE SHARED VARIANT BODY-ITEM SHAPE — one source
    for the site classifier and variant_enum_name (no drift): a
    line-start bare `Sym` opening a tuple variant (`Sym(u64),` or
    a multi-line `Sym(` opener), a struct variant (`Sym { x },` /
    `Sym {`), or a unit variant (`Sym,`). The bare-no-comma last
    item is deliberately NOT admitted (a lone line-start symbol is
    ambiguous with expression statements in other languages —
    conservative). In C the same shape is the multi-line ENUMERATOR
    declaration (`RED,` under `enum color {`) — also a definition."""
    if not stripped.startswith(symbol):
        return False
    rest = stripped[len(symbol):].lstrip()
    if not rest:
        return False
    tail = rest.rstrip()
    if rest[:1] in ("(", "{"):
        return tail.endswith((",", "(", "{", "}"))
    return tail == ","


def _field_decl(line: str, sym_esc: str) -> bool:
    """The member-FIELD declaration shape: SYM; preceded by a
    type word (duckdb's `bool use_heap_based_parser;`), not by a
    statement keyword (`return SYM;` is a use) and not by an
    assignment (`int x = SYM;` initializes, never declares)."""
    m = re.search(rf"(?<![\w.>:]){sym_esc}\s*;", line)
    if not m:
        return False
    before = line[:m.start()].rstrip()
    if not before or "=" in before:
        return False
    tm = re.search(r"([A-Za-z_]\w*|\*|&|>)\s*$", before)
    return bool(tm) and tm.group(1) not in _STMT_KEYWORDS


def _declarator(line: str, sym_esc: str) -> bool:
    """The DECLARATOR shape (the S30-108 v2, from the miss-class
    evidence): SYM( preceded by a return-type word — an
    identifier, a pointer/ref marker, or a template close `>`
    (duckdb's `optional_ptr<ParseResult> GetParseResult()`) —
    and NOT by a statement keyword (`return sqlite3MallocSize(`
    is a call) nor by a member-access `. -> ::` (a use). An
    EMPTY before (a line-start SYM( not ending in `;`) is the
    ENUM-VARIANT/ctor shape (polars' `UInt64(u64),`)."""
    m = re.search(rf"(?<![\w.>:]){sym_esc}\s*\(", line)
    if not m:
        return False
    before = line[:m.start()].rstrip()
    if not before:
        # the enum-variant/ctor shape: SYM( at line start, the
        # line not a `;`-terminated statement call
        return not line.rstrip().endswith(";")
    tm = re.search(r"([A-Za-z_]\w*|\*|&|>)\s*$", before)
    if not tm:
        return False        # `=`/`,`/`(`/etc before — a use
    if tm.group(1) == ">":
        # the template close only when an identifier IMMEDIATELY
        # precedes it (no space) — `a > SYM(` is a COMPARISON
        # (the S30-108b probe), `Result> SYM(` is a template
        return bool(re.search(r"[\w>]>\s*$", before))
    return tm.group(1) not in _STMT_KEYWORDS


def _out_of_line(line: str, sym_esc: str) -> bool:
    """The C++ out-of-line definition: `SYM::member(` present,
    the line NOT `;`-terminated, and the prefix before SYM::
    carrying ONLY the return declarator — any statement context
    (`{`, `;`, `=`) marks a use. `int Db::connect() {` defines
    (the return type precedes); `Db::connect();`,
    `Db::iterator it;`, and `int g() { return W::f(); }` are
    uses (the S30-108b probes: the v2 line-start-only shape
    missed the first and admitted the others)."""
    m = re.search(rf"\b{sym_esc}::\w+\s*\(", line)
    if not m:
        return False
    if line.rstrip().endswith(";"):
        return False
    return not re.search(r"[;{=]", line[:m.start()])


@dataclass(frozen=True)
class MemberSite:
    """One file where the symbol word-matches, with its role."""

    path: str
    role: str              # definition | use
    line: str = ""         # the first matching line (evidence)


@dataclass
class MemberLocation:
    """The lookup's outcome at one replay position."""

    symbol: str
    sha: str = ""
    sites: list = field(default_factory=list)   # MemberSite
    conflict_file_hits: int = 0    # excluded by the premise
    files_scanned: int = 0
    files_capped: int = 0          # beyond the bound, counted
    note: str = ""

    @property
    def definitions(self) -> list:
        return [s for s in self.sites
                if s.role == ROLE_DEFINITION]

    @property
    def anywhere(self) -> bool:
        """False = the invented class (the symbol word-matches
        nowhere at the position — the S30-106b boundary)."""
        return bool(self.sites) or self.conflict_file_hits > 0


def _git(repo, *args):
    # RR21-53: the report quotes a timeout=15 form from the stale
    # base — the LIVE code ran with NO timeout (an indefinitely
    # hanging git grep on a disk-thrashing monorepo froze the whole
    # unattended rebase), and a timeout without handling would CRASH
    # it (TimeoutExpired propagating out of locate_member, against
    # its own contract: 'never a crash, never a guess'). Bounded AND
    # tolerant: a timeout/OSError returns the synthetic failed
    # CompletedProcess every caller's rc!=0 path already handles —
    # the honest empty (rc 124, the conventional timeout code).
    cmd = ["git", "-C", str(repo), *args]
    try:
        return subprocess.run(
            cmd, capture_output=True, check=False, timeout=15,
            env=plumbing_env())
    except (subprocess.TimeoutExpired, OSError) as exc:
        return subprocess.CompletedProcess(
            args=cmd,
            returncode=124 if isinstance(exc, subprocess.TimeoutExpired)
            else 1,
            stdout=b"",
            stderr=f"git command failed: {exc}".encode("utf-8"))


def locate_member(repo, sha: str, symbol: str,
                  conflict_path: str = "",
                  max_files: int = 20) -> MemberLocation:
    """Locate a symbol's repo-wide presence at a commit: the
    WORD-BOUNDARY matches (the S30-106b review's law — plain
    substrings matched NORMALIZE for NORMAL), each matched file
    classified by its first matching line's shape, the conflict
    file's own hits EXCLUDED (counted separately — the premise
    is that the sides failed to carry the member THERE), the
    per-file scan capped with the overflow counted. A failed or
    empty grep is the honest empty (never a crash, never a
    guess)."""
    loc = MemberLocation(symbol=symbol, sha=sha)
    if not symbol or not re.fullmatch(r"[A-Za-z_]\w*", symbol):
        loc.note = "not a plain identifier — refused"
        return loc
    pat = rf"\b{re.escape(symbol)}\b"
    # sha="" greps the WORKTREE (the ladder's live mode — the
    # built prefix is checked out; a rev pins the historical
    # position — the census mode)
    args = ["grep", "-z", "-l", "-E", pat] + ([sha] if sha else [])
    r = _git(repo, *args)
    if r.returncode == 1 and not r.stdout:
        loc.note = ("nowhere at this position — the invented "
                    "class")
        return loc
    if r.returncode != 0:
        loc.note = "the repo-wide grep failed"
        return loc
    # -z -l entries are NUL-separated 'rev:path' — the rev
    # prefix stripped (paths with their own colons survive: the
    # FIRST colon is the separator)
    files = []
    for p in r.stdout.split(b"\0"):
        if not p:
            continue
        entry = p.decode("utf-8", "surrogateescape")
        files.append(entry.split(":", 1)[1]
                     if ":" in entry else entry)
    # the conflict file's own hits: the premise, excluded.
    # RR24-43: EXACT match after normalization — the old
    # endswith("/" + conflict_path) suffix leg discarded every
    # sibling crate's same-named file (crates/core/src/main.rs,
    # vendor/ext/src/main.rs under a src/main.rs conflict), leaving
    # `others` empty and the symbol unresolvable repo-wide; the
    # suffix can be a DIFFERENT file (the module's own S30-123
    # doctrine, spelled for includes, holds for sources too).
    norm_conflict = _norm_include_path(
        conflict_path.replace("\\", "/")) if conflict_path else ""
    others = []
    for f in files:
        if norm_conflict and _norm_include_path(f) == norm_conflict:
            loc.conflict_file_hits += 1
        else:
            others.append(f)
    loc.files_scanned = min(len(others), max_files)
    loc.files_capped = max(0, len(others) - max_files)
    def_shapes = [re.compile(s.format(sym=re.escape(symbol)))
                  for s in _DEF_SHAPES]
    for f in others[:max_files]:
        # -h suppresses the path/rev prefix — the entry is
        # 'lineno:text' in BOTH modes (the S30-114 live find: the
        # worktree entry lacks the rev prefix, the 4-part parse
        # left 'path:lineno:' on the line and the empty-before
        # shapes — the enum variant — never fired)
        g = _git(repo, "grep", "-E", "-h", "-n", pat,
                 *([sha] if sha else []), "--", f)
        if g.returncode != 0 or not g.stdout:
            continue
        # classify over the first _LINES_PER_FILE matching lines
        # (the S30-107 live probe: first-line-only read 3/13 of
        # the territory as use-only — the definition often sits
        # behind an earlier use or macro line); the EVIDENCE line
        # kept is the first DEFINITION line when one matches,
        # else the first matching line
        lines = g.stdout.decode(
            "utf-8", "surrogateescape").splitlines()
        texts = [ln.split(":", 1)[1] if ":" in ln else ln
                 for ln in lines[:_LINES_PER_FILE]]
        sym_esc = re.escape(symbol)
        role = ROLE_USE
        kept = texts[0] if texts else ""
        for text in texts:
            if any(p.search(text) for p in def_shapes) \
                    or _declarator(text, sym_esc) \
                    or _field_decl(text, sym_esc) \
                    or _out_of_line(text, sym_esc) \
                    or _variant_shape(text.strip(), symbol):
                role = ROLE_DEFINITION
                kept = text
                break
        loc.sites.append(MemberSite(path=f, role=role,
                                    line=kept.strip()[:160]))
    if not loc.sites and not loc.conflict_file_hits:
        loc.note = "nowhere at this position — the invented class"
    return loc


# --- M12-7 slice 3 (S30-109): the cross-file plan builder ---

#: the plan actions (closed v1)
ACTION_INCLUDE = "include"              # add the defining header
ACTION_ALREADY = "already_included"     # a side carries it — the
#                                       # member's absence has a
#                                       # different cause (the
#                                       # receiver-adaptation
#                                       # hint)
ACTION_NON_HEADER = "non_header"        # the site is not a
#                                       # header — no include
#                                       # action at v1
ACTION_MODULE_REF = "module_ref"        # the python-import /
#                                       # rust-use territory —
#                                       # a DIFFERENT arm (not
#                                       # the #include
#                                       # mechanism), not built
#                                       # at v1: the row
#                                       # abstains (the S30-109b
#                                       # review — the first
#                                       # draft proposed
#                                       # include-actions for
#                                       # .rs sites, nonsense)

_INCLUDE_LINE = re.compile(
    r"^\s*#\s*include\s+[\"<]([^\">]+)[\">]")

#: RR32-21: the membership gate over MASKED lines — the directive
#: prefix with the matcher's own spelling tolerance (hash-space
#: forms), pure code so never masked; the quotes the full matcher
#: needs are blanked by the masker.
_INC_PREFIX_MASKED = re.compile(r"^\s*#\s*include\b")


def _norm_include_path(p: str) -> str:
    """S30-123: THE EXACT-MATCH BOUNDARY'S SAFE CORE — normalize
    an include's inner path for COMPARISON only ('.' segments and
    repeated slashes collapse). NEVER suffix matching: a shared
    suffix can be a DIFFERENT header, and suppressing a needed
    include is the wrong direction — the INCLUDE-default (a
    redundant but compiling insert) is the safe one."""
    return "/".join(
        seg for seg in p.split("/") if seg not in (".", ""))


def _included_paths(text: str) -> set:
    """The normalized inner paths of every include line in the
    text (both bracket forms — the S30-123 comparison key).
    RR31-20: MEMBERSHIP binds on the MASKED line (the RR30-25
    anchor's own law — a real include keeps its '#include ' prefix
    in the masked view, only the quoted path blanks), and the PATH
    reads from the raw line at that index — a block comment's
    decorative '#include' put the header in `have` and suppressed
    the genuine insert (the rung returned None citing a header
    that exists only in a comment)."""
    if not text:
        return set()
    masked = _mask_strings_and_comments(text, "cpp").split("\n")
    out = set()
    for ln, mln in zip(text.split("\n"), masked):
        # RR32-21: the membership gate carries the matcher's own
        # SPELLING tolerance ('#  include' is legal) while staying
        # masked — the mask blanks the quotes, so the full matcher
        # cannot run on the masked line; the directive prefix (pure
        # code) can. The literal '#include' prefix was narrower than
        # the matcher it armed, so a spaced-hash existing line fell
        # out of `have` and the rung inserted a duplicate beside it.
        if not _INC_PREFIX_MASKED.match(mln):
            continue  # comment/string interior never binds
        m = _INCLUDE_LINE.match(ln)
        if m:
            out.add(_norm_include_path(m.group(1)))
    return out


def include_form_resolves(repo_root, conflict_path: str,
                          form: str, header: str) -> bool:
    """S30-124b: THE DERIVATION'S RESOLUTION GUARD — the derived
    form is admitted only when it resolves to THE SAME header
    under the verifier's own include model (the reparse's -I
    order: repo_root first, then the conflict file's directory).
    Without the guard, a shadowing name (a same-suffix include
    referencing a DIFFERENT file) would mis-text the insert, fail
    the reparse, and DEADLOCK the fire loop — the S30-124 claim
    that a mis-text 'never suppresses' was wrong under the loop
    dynamics: the rung re-derives the same wrong form on every
    re-fire, and the verbatim form (which always resolves via -I
    repo_root) never gets its chance."""
    from pathlib import Path as _P, PurePosixPath as _PP
    root = _P(repo_root)
    try:
        target = (root / header).resolve()
    except OSError:
        return False
    fd = _PP(conflict_path).parent if conflict_path \
        else _PP(".")
    for base in (_PP("."), fd):        # the reparse's -I order
        try:
            if (root / _P(str(base)) / form).resolve() == target:
                return True
        except OSError:
            continue
    return False


def observed_include_form(repo, header: str) -> str:
    """S30-124: THE FORM-DERIVATION (the corpus-measured note,
    built): the repo's own include lines ARE the convention's
    evidence — the measured distribution over 712 C-family corpus
    cases says the repo-relative form (the verbatim site path) is
    the convention for only 7% of include lines (file-relative
    33%, include-root 58%). The SHORTEST include-path text
    observed to reference `header` wins (header == x or header
    endswith '/'+x — the suffix rule is SAFE HERE unlike the
    ALREADY-check: a wrong match can only mis-TEXT an insert the
    reparse then verifies, never suppress a repair). The verbatim
    site path when no evidence (the reparse's -I repo_root always
    resolves it). One bounded grep per header (the basename —
    include-shaped lines only)."""
    from pathlib import PurePosixPath as _PP
    base = _PP(header).name
    if not base:
        return header
    # WORKTREE EVIDENCE ONLY — the live harness's materialized
    # repos ARE checked out (the rung's production context). A
    # HEAD-tree grep fallback was probed and REFUSED: on the big
    # corpora it ran minutes per header (unusable at ladder
    # time); the verbatim fallback covers the no-worktree case
    # (the reparse's -I repo_root always resolves it).
    g = _git(repo, "grep", "-h", "-F", base)
    if g.returncode != 0 or not g.stdout:
        return header
    best = ""
    for ln in g.stdout.decode(
            "utf-8", "surrogateescape").splitlines():
        m = _INCLUDE_LINE.match(ln.strip())
        if not m:
            continue
        x = m.group(1)
        if header == x or header.endswith("/" + x):
            if not best or len(x) < len(best):
                best = x
    return best or header


@dataclass(frozen=True)
class PlanRow:
    """One located site's planned action (read-only evidence:
    the ACTING edit is the ladder's composition, slice 4)."""

    path: str            # the defining site's file
    action: str          # the closed vocabulary above
    header: str = ""     # the INCLUDE action's header path
    role: str = ""       # the site's located role
    line: str = ""       # the evidence line


@dataclass
class CrossFilePlan:
    """The read-only cross-file repair plan over the located
    definition sites: every DEFINITION site classified, the
    counts honest, NOTHING edited."""

    rows: list = field(default_factory=list)   # PlanRow
    note: str = ""

    def counts(self) -> dict:
        out: dict = {}
        for r in self.rows:
            out[r.action] = out.get(r.action, 0) + 1
        return out


def cross_file_plan(location: MemberLocation,
                    *sides: str) -> CrossFilePlan:
    """Build the plan over a lookup's DEFINITION sites, given the
    conflict file's SIDES (and base, any text): the INCLUDE-UNION
    of all sides' include lines is the repair context — a header
    ALREADY in the union needs no include (the member's absence
    is a different cause, the receiver-adaptation hint); a
    HEADER site missing from the union takes the INCLUDE action
    (the classic cross-TU repair); a NON-HEADER site (.c/.cpp —
    the definition lives in an implementation file) abstains at
    v1 (carrying an implementation's declaration is the
    member-inject arm's territory, slice 4). USE sites are not
    planned (a use does not make the member available)."""
    included = set()      # normalized inner paths (S30-123)
    # RR32-22: the membership scan reads MASKED lines (the
    # _included_paths form) — a comment-interior '#include' matched
    # the RAW scan and classified the genuine include
    # ACTION_ALREADY, abstaining the deterministic cross-file repair.
    for text in sides:
        _masked = _mask_strings_and_comments(text or "", "cpp")
        for ln, mln in zip((text or "").splitlines(),
                           _masked.splitlines()):
            if not _INC_PREFIX_MASKED.match(mln):
                continue   # comment/string interior never binds
            m = _INCLUDE_LINE.match(ln)
            if m:
                included.add(_norm_include_path(m.group(1)))
    plan = CrossFilePlan()
    for site in location.definitions:
        if site.path.endswith((".py", ".rs")):
            # the module-reference systems — a different arm
            plan.rows.append(PlanRow(
                path=site.path, action=ACTION_MODULE_REF,
                role=site.role, line=site.line))
            continue
        if not site.path.endswith((".h", ".hh", ".hpp", ".hxx",
                                   ".inc")):
            plan.rows.append(PlanRow(
                path=site.path, action=ACTION_NON_HEADER,
                role=site.role, line=site.line))
            continue
        header = site.path
        # S30-123: the comparison over NORMALIZED paths (both
        # bracket forms — the regex captures either; '.' and
        # repeated-slash variants equal). Exact-by-normalization
        # only: the suffix temptation is REFUSED (a shared suffix
        # can be a different header).
        if _norm_include_path(header) in included:
            plan.rows.append(PlanRow(
                path=site.path, action=ACTION_ALREADY,
                header=header, role=site.role, line=site.line))
        else:
            plan.rows.append(PlanRow(
                path=site.path, action=ACTION_INCLUDE,
                header=header, role=site.role, line=site.line))
    if not plan.rows:
        plan.note = ("no definition sites — nothing to plan "
                     "(the lookup's note carries why)")
    return plan


def apply_include_rows(whole: str, headers: list) -> "str | None":
    """M12-7 slice 4 (S30-110): THE ACTING INCLUDE EDIT — insert
    the plan's INCLUDE headers into the merged buffer: after the
    LAST existing #include line (or at the very top when none),
    deduplicated (an already-present include is never re-added),
    one line per header, the exact '#include "path"' form.
    None when nothing to insert (every header present, or no
    headers). The ladder's law: one deterministic transform,
    re-verified by the caller's parse. S30-123: the dedup keys on
    the NORMALIZED inner path over BOTH bracket forms — an
    existing '#include <h>' (or an 'a/./b.h' variant) suppresses
    the 'a/b.h' insert; exact-by-normalization, never suffix."""
    have = _included_paths(whole)
    missing = []
    for h in headers:
        # RR31-20: the raw substring leg (`line not in whole`) read
        # comment interiors too — the masked membership set alone
        # decides (it already covers both bracket forms and the
        # a/./b.h spellings via the S30-123 normalization).
        if (_norm_include_path(h) not in have
                and h not in missing):
            missing.append(h)
    if not missing:
        return None
    # RR24-44: the inserted row speaks the FILE's convention — a
    # bare-LF row in a CRLF file ships mixed endings.
    crlf = "\r\n" in whole
    lines = whole.split("\n")
    # RR30-25: the anchor scans MASKED lines (the RR17-40 law the
    # use-scan below already follows) — a block comment's decorative
    # '#include' line bound the raw scan's last anchor and the
    # restore landed INSIDE the comment (the reparse rejects the
    # insert and the ladder burns its round citing the wrong root).
    # A real include keeps its '#include ' prefix in the masked view;
    # only the quoted path is masked.
    masked = _mask_strings_and_comments(whole, "cpp").split("\n")
    last_inc = -1
    for i, ln in enumerate(masked):
        # RR34-14: the ANCHOR seat takes the membership seat's own
        # spelling law (_INC_PREFIX_MASKED) — the literal '#include'
        # prefix missed '#  include' (legal C; a spaced-hash LAST
        # include anchored stale and the restore landed earlier).
        if _INC_PREFIX_MASKED.match(ln):
            last_inc = i
    inserts = [f'#include "{h}"' + ("\r" if crlf else "")
               for h in missing]
    if last_inc < 0:
        # RR13-09: never line 0 — delegate to families' anchor (the
        # #ifndef guard region is a C header's include territory).
        from capybase.families import import_insert_at
        idx = import_insert_at(lines)
        return "\n".join(lines[:idx] + inserts + lines[idx:])
    out = lines[:last_inc + 1] + inserts + lines[last_inc + 1:]
    return "\n".join(out)


# --- the rust module-path resolver (S30-113: the module-ref
# --- arm's first slice — derive by convention, VERIFIED) ---

_MOD_DECL = re.compile(
    r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+(\w+)\s*;",
    re.M)      # re.M: declarations live on ANY line —
    #           # ^ anchored at the string start matched only
    #           # the FIRST declaration (the S30-113 pin catch)


def _nearest_cargo(repo, path: str):
    """The nearest Cargo.toml walking up from a repo-relative
    path: (crate_root, crate_name) with the name normalized
    (dashes -> underscores, rust's extern-crate rule), or None.
    Reading the WORKTREE (the resolver's live mode)."""
    from pathlib import Path as _P
    cur = (_P(repo) / path).parent
    for _ in range(24):            # a bounded walk
        manifest = cur / "Cargo.toml"
        if manifest.is_file():
            try:
                text = manifest.read_text(encoding="utf-8",
                                          errors="replace")
            except OSError:
                return None
            m = re.search(r"^\s*name\s*=\s*\"([^\"]+)\"",
                          text, re.M)
            if not m:
                return None
            return (cur, m.group(1).replace("-", "_"))
        if cur == _P(repo):
            break
        cur = cur.parent
    return None


def _module_path(crate_root, def_path: str):
    """The module path by the STANDARD layout convention: the
    file relative to the crate's src/, `mod.rs` naming its
    directory, a plain `x.rs` the module `x`, lib.rs/main.rs the
    crate root. None for a non-src layout (build.rs, tests/,
    examples/ — outside the convention, refused)."""
    from pathlib import PurePosixPath as _PP
    try:
        rel = _PP(def_path).relative_to(_PP(str(crate_root)))
    except ValueError:
        return None
    parts = list(rel.parts)
    if len(parts) < 2 or parts[0] != "src":
        return None
    fname = parts[-1]
    dirs = parts[1:-1]
    if fname in ("lib.rs", "main.rs", "mod.rs"):
        return dirs
    stem = fname[:-3] if fname.endswith(".rs") else None
    if stem is None or not stem.isidentifier():
        return None
    return dirs + [stem]


def _mod_declared(parent_file, comp: str) -> bool:
    """True when the parent module's file declares `mod comp;`
    (pub and plain, the visibility-agnostic check)."""
    try:
        text = parent_file.read_text(encoding="utf-8",
                                     errors="replace")
    except OSError:
        return False
    return any(m.group(1) == comp
               for m in _MOD_DECL.finditer(text))


def _chain_verified(crate_root, mod_path: list) -> bool:
    """The never-invent VERIFICATION: every module component
    must be declared in its parent module's file — the first in
    src/lib.rs or src/main.rs (library AND binary crate roots,
    RR21-59: a pure-binary crate has no lib.rs to read), each
    next in the parent directory's mod.rs or the parent's .rs
    file (the Rust 2018 layout, at ANY depth — a parent .rs
    declaring mod b; for a/b/ is just as legal two levels down)."""
    from pathlib import Path as _P
    src = _P(crate_root) / "src"
    prefix: list = []
    for comp in mod_path:
        if prefix:
            candidates = [
                src.joinpath(*prefix) / "mod.rs",
                src.joinpath(*prefix).with_suffix(".rs")]
        else:
            candidates = [src / "lib.rs", src / "main.rs"]
        if not any(_mod_declared(c, comp) for c in candidates):
            return False
        prefix.append(comp)
    return True


VARIANT_ENUM_SCAN_MAX = 200
_ENUM_DECL = re.compile(r"(?:pub\s+)?enum\s+([A-Za-z_]\w*)")


def variant_enum_name(repo, def_path: str, symbol: str) -> "str | None":
    """S30-116: THE VARIANT-AWARE PATH — the enum container of a
    VARIANT definition (the resolver's kind-blindness closed at the
    derivation seat): when `symbol`'s definition line in def_path is
    VARIANT-shaped (a line-start `Sym(`, `Sym {`, or `Sym,` body
    item — never the enum itself, an fn, or an impl), the use line
    must be ENUM-QUALIFIED (`use ...::Enum::Sym;` — rust admits a
    variant import only through its enum; the S30-115b probe showed
    the bare form dies E0432 at the fire-site and never adopts).
    The container comes from a BOUNDED backward scan from the
    variant line for the nearest `enum NAME` declaration. None on
    every refusal (not variant-shaped, no enclosing enum within the
    bound, the file unreadable) — and a WRONG nearest-enum guess
    cannot escape: the emitted line dies at the cargo re-gate (the
    fire-site's all-or-nothing adoption is the verifier)."""
    from pathlib import Path as _P
    try:
        text = (_P(repo) / def_path).read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return None
    lines = text.split("\n")
    # the FIRST variant-shaped definition line for the symbol (the
    # SHARED shape predicate — the same one the site classifier
    # uses; S30-116b: the classifier previously admitted only the
    # tuple form, so unit/struct variants never reached this seat)
    at = -1
    for i, ln in enumerate(lines):
        if _variant_shape(ln.strip(), symbol):
            at = i
            break
    if at < 0:
        return None
    lo = max(0, at - VARIANT_ENUM_SCAN_MAX)
    for j in range(at - 1, lo - 1, -1):
        m = _ENUM_DECL.search(lines[j])
        if m:
            return m.group(1)
    return None


def resolve_use_line(repo, def_path: str, conflict_path: str,
                     symbol: str) -> "str | None":
    """The rust module-path resolver (the module-ref arm's slice
    1): the use line that makes `symbol` (defined at def_path)
    visible in the conflict file — DERIVED BY CONVENTION and
    VERIFIED: every module component of the def file's path must
    have its `mod` declaration in the parent module's file (the
    never-invent law — the S30-111 finding killed reuse-verbatim;
    this resolver synthesizes from STRUCTURE and refuses when the
    layout does not check out). Same crate -> `crate::...`; a
    different crate -> the crate's normalized name. None on any
    refusal (no manifest, a non-src layout, an unverifiable mod
    chain, a non-identifier symbol)."""
    from pathlib import Path as _P
    if not re.fullmatch(r"[A-Za-z_]\w*", symbol):
        return None
    def_crate = _nearest_cargo(repo, def_path)
    if def_crate is None:
        return None
    crate_root, crate_name = def_crate
    # the ABSOLUTE file path (the repo-relative def_path joined
    # to the repo — the module path computes against the crate
    # root's absolute form)
    mod_path = _module_path(crate_root,
                            str(_P(repo) / def_path))
    if mod_path is None:
        return None
    # THE NEVER-INVENT VERIFICATION: the convention's chain must
    # check out against the real mod declarations, else refuse
    if not _chain_verified(crate_root, mod_path):
        return None
    conf_crate = _nearest_cargo(repo, conflict_path) \
        if conflict_path else None
    prefix = "crate" if (conf_crate
                         and conf_crate[0] == crate_root) \
        else crate_name
    return "use " + "::".join([prefix, *mod_path, symbol]) + ";"


def apply_use_line(whole: str, use_line: str) -> "str | None":
    """S30-114: THE ACTING USE EDIT — insert a resolved use line
    into the merged buffer under the rust placement law: after
    the LAST existing `use` item (the import block's end); when
    none, after the file's LEADING meta region (inner doc
    comments `//!`, attributes `#![...]`, and ordinary comments —
    never before them, they must head the file), i.e. before the
    first real item line. Deduplicated (an identical use line is
    never re-added). None when nothing to insert."""
    if not use_line:
        return None
    # RR17-40: braces inside strings/comments never nest — mask the
    # WHOLE text once (length-preserving, raw-string-aware) and both
    # count and DETECT on the masked lines: an unbalanced brace in a
    # literal ('let s = "{";') used to skew depth permanently and
    # suppress every later use, and a 'use' inside a string or a
    # commented-out '//' line used to count as an import item.
    masked_whole = _mask_strings_and_comments(whole, "rust")
    # RR38-99: the dedup binds on the MASKED text too (RR31-20's own
    # law, one function up) — the raw substring test let a
    # commented-out or quoted copy of the line suppress the genuine
    # insert. A use line carries no string or comment, so a real
    # occurrence survives the mask verbatim (an existing `pub use`
    # of the same path still dedups); only the false matches blank.
    if use_line in masked_whole:
        return None
    # RR24-44: the inserted use speaks the FILE's convention (both
    # insertion paths — after the block, or after the meta region).
    crlf = "\r\n" in whole
    use_entry = use_line + ("\r" if crlf else "")
    lines = whole.split("\n")
    masked = masked_whole.split("\n")
    last_use = -1
    depth = 0
    in_use_block = False
    for i, ln in enumerate(masked):
        stripped = ln.strip()
        # RR17-40: a GROUPED use (use std::{ ... };) opens with a
        # 'use '/'pub use ' line that does not end in ';' — the
        # block spans from that opener through its depth-0 ';'
        # terminator line; a single-line use opens and closes on
        # the same line (the old single-line test missed grouped
        # blocks entirely and spliced mid-imports or before them).
        # pub use rides the same law (the old test never saw it).
        if depth == 0 and (stripped.startswith("use ")
                           or stripped.startswith("pub use ")):
            in_use_block = True
        depth += ln.count("{") - ln.count("}")
        # after the line's own braces: a closer '};' brings depth
        # back to 0 ON its line, so the terminator test must see
        # the post-line depth
        if in_use_block and depth == 0 and stripped.endswith(";"):
            last_use = i   # RR12-55: never inside mod tests scope
            in_use_block = False
    if last_use >= 0:
        out = lines[:last_use + 1] + [use_entry] + lines[last_use + 1:]
        return "\n".join(out)
    # no existing uses: after the leading meta region — INNER
    # attributes (#![...]) and comments only; an OUTER attribute
    # (#[...]) belongs to the FIRST ITEM and BREAKS the scan
    # (the S30-114b review: inserting between #[derive(Debug)]
    # and its struct orphans the attribute — broken output)
    insert_at = 0
    i = 0
    while i < len(lines):
        stripped = lines[i].lstrip()
        if stripped.startswith("#!["):
            # RR38-100: an inner attribute may SPAN lines
            # (`#![allow(` ... `)]`, or a doc string carrying a
            # newline) — the region runs through its closing ']' on
            # the MASKED view (the last_use walk's own machinery: a
            # bracket inside a string never counts); the line-shape
            # scan put the insert on the line after the OPENER,
            # inside the attribute. An attribute that never closes
            # has no safe seat — decline.
            depth = 0
            j = i
            while j < len(lines):
                depth += masked[j].count("[") - masked[j].count("]")
                if depth <= 0:
                    break
                j += 1
            if depth > 0:
                return None
            insert_at = i = j + 1
            continue
        if (stripped.startswith("//!") or stripped.startswith("//")
                or not stripped):
            insert_at = i = i + 1
            continue
        break
    out = lines[:insert_at] + [use_entry] + lines[insert_at:]
    return "\n".join(out)
