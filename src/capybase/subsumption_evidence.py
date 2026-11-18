"""Delta-containment evidence for the subsumption adjudication.

The adjudicator decides whether the smaller side's changes survive a
rewrite. Its deterministic evidence used to be "the smaller side's added
lines that appear nowhere in the rewriting side's FILE" — blind to two
shapes where the lines are textually absent but already covered:

- MOVED code (tikv-0015): the rewrite moved the touched functions into a
  file it declares (`mod scheduler;`), already speaking the smaller
  side's renamed identifiers (start_ts, commit_ts). Every "absent" line
  is a rename the moved code adopted.
- RE-INDENTED base code (sqlite-0080): wrapping a loop in an `if`
  re-adds every line of it; those lines are BASE content the rewrite
  restructured, not additions of the smaller side.

``classify_loser_delta`` sorts each added line the winner's file lacks
into: reformatted base content (whitespace-insensitive equal to a base
line — exact only: a near-base variant like `>` becoming `>=` is a real
change and stays evidence), moved (verbatim in a winner tree file),
adopted (every identifier the line introduces — distinctive, code only —
already used by the winner's file or tree), or absent (real evidence,
shown with the winner's nearest counterpart line when one exists).
``gather_winner_tree`` reads the winner's related files: those its text
declares (rust `mod`, C/C++ `#include "..."`, python relative imports)
and those it added in the same directory.
"""

from __future__ import annotations

import difflib
import functools
import posixpath
import re
import subprocess
from dataclasses import dataclass, field

from capybase.git_backend import session_git_env

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"|\'(?:[^\'\\\n]|\\.)*\'')
_SLASH_COMMENTS = ("//", "/*", "*")
_COMMENT_LEADS = {
    "c": _SLASH_COMMENTS, "cpp": _SLASH_COMMENTS, "c++": _SLASH_COMMENTS,
    "rust": _SLASH_COMMENTS, "go": _SLASH_COMMENTS, "java": _SLASH_COMMENTS,
    "javascript": _SLASH_COMMENTS, "typescript": _SLASH_COMMENTS,
    "csharp": _SLASH_COMMENTS, "kotlin": _SLASH_COMMENTS,
    "swift": _SLASH_COMMENTS, "php": _SLASH_COMMENTS + ("#",),
    "python": ("#",), "ruby": ("#",), "shell": ("#",), "cmake": ("#",),
    "yaml": ("#",), "toml": ("#",), "perl": ("#",), "r": ("#",),
    "sql": ("--",), "lua": ("--",), "haskell": ("--",),
}
_PROSE_SUFFIXES = (".md", ".markdown", ".rst", ".txt", ".adoc")
#: the nearest winner line is shown only when it is a VARIANT of the
#: added line (boilerplate like two different #include lines sits ~0.7)
_COUNTERPART_CUTOFF = 0.8
#: an identifier shorter than this never proves adoption (`i`, `x`,
#: `len` are everywhere)
_MIN_IDENT = 4
#: keywords are never identifiers a side "introduces" (`using`,
#: `namespace`, `static` appear in every tree)
_KEYWORDS = frozenset("""
abstract alignas alignof and as asm async auto await bool break case catch
char class const consteval constexpr constinit continue crate decltype def
default del delete do double dyn elif else enum except explicit export extern
false final finally float fn for friend from func global go goto if impl
import in inline int interface is lambda let long loop match mod move mut
namespace new noexcept nonlocal not nullptr operator or override package pass
private protected pub public raise ref register return self Self short signed
sizeof static struct super switch template this throw trait true try type
typedef typename union unsafe unsigned use using var virtual void volatile
where while with yield None True False
""".split())

TREE_MAX_FILES = 12
TREE_MAX_FILE_BYTES = 300_000
TREE_MAX_TOTAL_BYTES = 1_000_000


@dataclass
class LoserDelta:
    """The smaller side's added lines that its rival's file lacks."""

    absent: list = field(default_factory=list)   # (line, counterpart|None)
    reformatted: int = 0
    comments: int = 0
    moved: list = field(default_factory=list)    # (line, tree path)
    adopted: list = field(default_factory=list)  # (line, idents, tree paths)
    moved_definitions: list = field(default_factory=list)  # (name, path)

    @property
    def covered(self) -> int:
        return (self.reformatted + self.comments + len(self.moved)
                + len(self.adopted))

    def summary(self) -> dict:
        return {"absent": len(self.absent), "reformatted": self.reformatted,
                "comments": self.comments, "moved": len(self.moved),
                "adopted": len(self.adopted),
                "moved_definitions": len(self.moved_definitions)}


def _squash(line: str) -> str:
    return "".join(line.split())


def _comment_leads(language: str | None) -> tuple:
    return _COMMENT_LEADS.get((language or "").lower(), ())


def _is_comment(line: str, leads: tuple) -> bool:
    s = line.lstrip()
    if not (bool(leads) and s.startswith(leads) and not s.startswith(
            ("#include", "#define", "#if", "#else", "#endif", "#pragma",
             "#undef", "#[", "#!"))):
        return False
    # RR42-19 (RF-880): the "*" lead exists for block-comment
    # CONTINUATION lines — and it matched every C dereference statement
    # (`*p = 42;`, `*p + 7);`): a loser's real statement classified
    # "comment" and the evidence claimed the loser only added comments
    # (the false-covered verdict at four takeover seats). A comment line
    # is the continuation SHAPE only (bare `*`, `* text`, `**` banners,
    # a bare `*/`), never `;`-terminated; a closed `/* ... */` followed
    # by code is code.
    if s.startswith("/*"):
        end = s.find("*/", 2)
        return end < 0 or not s[end + 2:].strip()
    if s.startswith("*/"):
        return not s[2:].strip()
    if s.startswith("*"):
        rest = s[1:]
        if rest and not (rest[0].isspace() or rest[0] == "*"):
            return False
        if s.rstrip().endswith(";"):
            return False
    return True


def _reblocked_base(squashed: str, base_squashed: set) -> str | None:
    """`if (c) stmt;` re-blocked as `if (c) {`: the added line minus its
    trailing block brace is an exact token PREFIX of a base line. Returns
    that base line's remaining tail (`stmt;` — the re-blocked statement
    that follows as its own line), or None.

    RR42-28: the guard keys on the SHAPE — a parenthesized condition
    closing right before the brace — never a character count: the old
    `len < 8` refused this docstring's own example (squashed `if(c){`
    is 6 chars), filing every short-condition re-block's body ABSENT.
    RR42-27: candidates are scanned SORTED — set iteration order is the
    hash seed's, and the must-survive tail flipped between runs."""
    if not squashed.endswith("{"):
        return None
    head = squashed[:-1]
    if not head.endswith(")") or "(" not in head:
        return None
    for b in sorted(base_squashed):
        if b.startswith(head) and b != head:
            return b[len(head):]
    return None


#: RR42-26 (RF-880, masker-first): comment text never contributes
#: identifiers — but only the file's OWN comment syntax is comment
#: (keyed on its comment leads): Python's and Lua's `//` is floor
#: division, and masking it hid the loser's `per_page` — `ratio =
#: total_count // per_page` read ADOPTED. A `/* */` comment spans
#: lines (an unclosed one runs to the end of the text).
_COMMENT_SHAPES = {
    "//": r"(?s:/\*.*?(?:\*/|\Z))|//[^\n]*",
    # RR43-08 (RF-891, masker parity): the old lookahead (?![\w!\[])
    # exempted EVERY no-space comment (#TODO, #type:, #fixme) — their
    # words entered winner_idents and a loser line whose only new
    # ident was named there classifed ADOPTED (a winner carrying only
    # `#TODO: wire scheduler_state` false-covered the loser's real
    # `if scheduler_state:`). The exclusion shrinks to exactly the
    # non-comment shapes: `#!` (shebang) and `#[` (Rust attribute);
    # `$#` stays excluded by the lookbehind.
    "#": r"(?<![\w$])#(?![!\[])[^\n]*",
    # a dash run glued to a symbol is a Haskell operator (`-->`)
    "--": r"--+(?![-!#$%&*+./<=>?@\\^|~:])[^\n]*",
}


@functools.lru_cache(maxsize=None)
def _masker(leads: tuple) -> re.Pattern:
    # strings and comments lex in ONE leftmost pass — stripping strings
    # first let an apostrophe inside a comment pair with a later quote
    # and swallow the code between them
    return re.compile("|".join(
        [_STRING.pattern]
        + [p for lead, p in _COMMENT_SHAPES.items() if lead in leads]))


def _code_idents(text: str, leads: tuple = ()) -> set[str]:
    return set(_IDENT.findall(_masker(leads).sub(" ", text))) - _KEYWORDS


def _definition_names(text: str, language: str | None) -> set[str]:
    lang = (language or "").lower()
    if lang == "rust":
        pat = r"\b(?:fn|struct|enum|trait|type|union|mod)\s+([A-Za-z_]\w*)"
    elif lang == "python":
        pat = r"^\s*(?:async\s+def|def|class)\s+([A-Za-z_]\w*)"
    elif lang in ("c", "cpp", "c++"):
        pat = (r"^(?:[A-Za-z_][\w:<>,\s\*&]*?[\s\*&])?"
               r"((?:[A-Za-z_]\w*::)*[A-Za-z_]\w*)\s*\([^;]*$"
               r"|^\s*(?:struct|class|enum|union)\s+([A-Za-z_]\w*)\s*\{?\s*$")
    else:
        return set()
    out = set()
    for m in re.finditer(pat, text, re.MULTILINE):
        name = next((g for g in m.groups() if g), "")
        name = name.rsplit("::", 1)[-1]
        if name and name not in ("if", "for", "while", "switch", "return",
                                 "sizeof"):
            out.add(name)
    return out


def classify_loser_delta(winner_text: str, loser_text: str, base_text: str,
                         *, tree: dict | None = None,
                         language: str | None = None,
                         path: str = "") -> LoserDelta:
    tree = tree or {}
    out = LoserDelta()
    winner_lines = (winner_text or "").splitlines()
    winner_set = {l.strip() for l in winner_lines}
    base_squashed = {_squash(l) for l in (base_text or "").splitlines()}
    prose_file = path.lower().endswith(_PROSE_SUFFIXES)
    leads = () if prose_file else _comment_leads(language)
    base_idents = _code_idents(base_text or "", leads)
    winner_idents = _code_idents(winner_text or "", leads)
    tree_lines = {p: {l.strip() for l in t.splitlines()}
                  for p, t in tree.items()}
    tree_idents = {p: _code_idents(t, leads) for p, t in tree.items()}
    diff = difflib.unified_diff(
        (base_text or "").splitlines(), (loser_text or "").splitlines(),
        lineterm="", n=0)
    candidates = []
    tails: list[str] = []
    for ln in diff:
        if not ln.startswith("+") or ln.startswith("+++"):
            continue
        content = ln[1:].strip()
        if not content or content in winner_set:
            continue
        squashed = _squash(content)
        if squashed in tails:
            tails.remove(squashed)
            out.reformatted += 1
            continue
        if squashed in base_squashed:
            out.reformatted += 1
            continue
        tail = _reblocked_base(squashed, base_squashed)
        if tail is not None:
            out.reformatted += 1
            if tail:
                tails.append(tail)
            continue
        if _is_comment(content, leads):
            out.comments += 1
            continue
        home = next((p for p, ls in tree_lines.items() if content in ls), None)
        if home is not None:
            out.moved.append((ln[1:].rstrip(), home))
            continue
        new = {i for i in _code_idents(content, leads) if i not in base_idents}
        if (new and not prose_file
                and all(len(i) >= _MIN_IDENT for i in new)):
            homes = []
            for ident in sorted(new):
                if ident in winner_idents:
                    continue
                where = [p for p, ids in tree_idents.items() if ident in ids]
                if not where:
                    homes = None
                    break
                homes.extend(where)
            if homes is not None:
                out.adopted.append((ln[1:].rstrip(), sorted(new),
                                    sorted(set(homes))))
                continue
        candidates.append(ln[1:].rstrip())
    candidates.sort(key=lambda s: -len(s.strip()))
    winner_stripped = [l.strip() for l in winner_lines if l.strip()]
    for line in candidates:
        near = difflib.get_close_matches(
            line.strip(), winner_stripped, n=1, cutoff=_COUNTERPART_CUTOFF)
        out.absent.append((line, near[0] if near else None))
    if tree:
        deleted = (_definition_names(base_text or "", language)
                   - _definition_names(winner_text or "", language))
        for name in sorted(deleted):
            home = next((p for p, t in tree.items()
                         if name in _definition_names(t, language)), None)
            if home is not None:
                out.moved_definitions.append((name, home))
    return out


# --------------------------------------------------------------------------
# the winner's related files
# --------------------------------------------------------------------------


def declared_files(path: str, text: str, language: str | None) -> list[str]:
    """Repo paths the file's own text declares as its neighbours."""
    lang = (language or "").lower()
    d = posixpath.dirname(path)
    out: list[str] = []
    if lang == "rust":
        stem = posixpath.basename(path)
        mod_dir = (d if stem in ("mod.rs", "lib.rs", "main.rs")
                   else posixpath.splitext(path)[0])
        for m in re.finditer(
                r"^\s*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_]\w*)\s*;",
                text, re.MULTILINE):
            name = m.group(1)
            out += [posixpath.join(mod_dir, f"{name}.rs"),
                    posixpath.join(mod_dir, name, "mod.rs")]
    elif lang in ("c", "cpp", "c++"):
        for m in re.finditer(r'^\s*#\s*include\s*"([^"]+)"', text,
                             re.MULTILINE):
            inc = m.group(1)
            out += [posixpath.normpath(posixpath.join(d, inc)), inc]
    elif lang == "python":
        for m in re.finditer(r"^\s*from\s+(\.+)([\w.]*)\s+import\s+([^\n#]+)",
                             text, re.MULTILINE):
            up, mod, names = len(m.group(1)), m.group(2), m.group(3)
            root = d
            for _ in range(up - 1):
                root = posixpath.dirname(root)
            if mod:
                rel = posixpath.join(root, *mod.split("."))
                out += [rel + ".py", posixpath.join(rel, "__init__.py")]
            else:
                for name in re.findall(r"[A-Za-z_]\w*", names):
                    out += [posixpath.join(root, f"{name}.py"),
                            posixpath.join(root, name, "__init__.py")]
    seen, uniq = set(), []
    for p in out:
        while p.startswith("./"):
            p = p[2:]
        if p and p != path and not p.startswith("../") and p not in seen:
            seen.add(p)
            uniq.append(p)
    return uniq


def _git(repo, *args, timeout=60):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True,
        stdin=subprocess.DEVNULL, env=session_git_env(), timeout=timeout,
        check=False)


def gather_winner_tree(repo, path: str, language: str | None, winner: str,
                       winner_text: str) -> dict[str, str]:
    """The winner's related files at its own revision (HEAD for the
    current side, REBASE_HEAD for the replayed side): the files its
    text declares, then the files it ADDED in the same directory since
    the pick's base (REBASE_HEAD^). Bounded; binary files skipped;
    any failure yields what was read so far."""
    rev = "HEAD" if winner == "current" else "REBASE_HEAD"
    paths = declared_files(path, winner_text or "", language)
    try:
        r = _git(repo, "diff", "--name-only", "-z", "--diff-filter=A",
                 "REBASE_HEAD^", rev, "--",
                 posixpath.dirname(path) or ".")
        if r.returncode == 0:
            # RR58-44: PATHS decode surrogateescape (the roster's path
            # law) — replace mints U+FFFD into a non-UTF-8 path and the
            # cat-file below cannot resolve a path that no longer
            # byte-matches the index (the file silently drops from the
            # winner tree; the moved/adopted evidence under-fires).
            paths += [p for p in r.stdout.decode(
                "utf-8", "surrogateescape").split("\0")
                if p and p != path and p not in paths]
    except (OSError, subprocess.SubprocessError):
        pass
    tree: dict[str, str] = {}
    total = 0
    for p in paths:
        if len(tree) >= TREE_MAX_FILES or total >= TREE_MAX_TOTAL_BYTES:
            break
        try:
            r = _git(repo, "cat-file", "blob", f"{rev}:{p}")
        except (OSError, subprocess.SubprocessError):
            continue
        blob = r.stdout
        if (r.returncode != 0 or not blob or b"\0" in blob[:8000]
                or len(blob) > TREE_MAX_FILE_BYTES):
            continue
        tree[p] = blob.decode("utf-8", "surrogateescape")
        total += len(blob)
    return tree
