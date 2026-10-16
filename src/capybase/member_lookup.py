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
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True, check=False, env=plumbing_env())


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
    # the conflict file's own hits: the premise, excluded
    others = []
    for f in files:
        if conflict_path and (f == conflict_path
                              or f.endswith("/" + conflict_path)):
            loc.conflict_file_hits += 1
        else:
            others.append(f)
    loc.files_scanned = min(len(others), max_files)
    loc.files_capped = max(0, len(others) - max_files)
    def_shapes = [re.compile(s.format(sym=re.escape(symbol)))
                  for s in _DEF_SHAPES]
    for f in others[:max_files]:
        g = _git(repo, "grep", "-E", "-n", pat,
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
        texts = [ln.split(":", 3)[-1]
                 if ln.count(":") >= 3 else ln
                 for ln in lines[:_LINES_PER_FILE]]
        sym_esc = re.escape(symbol)
        role = ROLE_USE
        kept = texts[0] if texts else ""
        for text in texts:
            if any(p.search(text) for p in def_shapes) \
                    or _declarator(text, sym_esc) \
                    or _field_decl(text, sym_esc) \
                    or _out_of_line(text, sym_esc):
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
    included = set()
    for text in sides:
        for ln in (text or "").splitlines():
            m = _INCLUDE_LINE.match(ln)
            if m:
                included.add(m.group(1))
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
        if header in included:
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
    re-verified by the caller's parse."""
    missing = []
    for h in headers:
        line = f'#include "{h}"'
        if line not in whole and h not in missing:
            missing.append(h)
    if not missing:
        return None
    lines = whole.split("\n")
    last_inc = -1
    for i, ln in enumerate(lines):
        if ln.lstrip().startswith("#include"):
            last_inc = i
    inserts = [f'#include "{h}"' for h in missing]
    if last_inc < 0:
        return "\n".join(inserts) + "\n" + whole
    out = lines[:last_inc + 1] + inserts + lines[last_inc + 1:]
    return "\n".join(out)
