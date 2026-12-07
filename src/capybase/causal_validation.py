"""P22-P25 (the S29-224 arc): typed validation evidence, diagnostic
normalization, and the causal delta classifier — the PURE layer.

The question the arc answers is not "did the diagnostic originate
inside the conflict?" but "did this diagnostic exist before this
candidate?":

    T = pristine replay target before applying the commit
    C = proposed merged/rebased candidate
    V(T), V(C) = validation results
    dV = V(C) - V(T)

Design invariants (any change violating one is a bug):

- UNKNOWN IS NOT PASS and never silently becomes FAIL either: an
  oracle that could not run (missing tool, timeout, infra noise) is
  carried as UNKNOWN through every layer.
- Line numbers are SUPPORTING metadata, never identity: the same
  diagnostic at a different line is the same diagnostic.
- CONSERVATIVE IN THE SAFE DIRECTION: when two diagnostics might or
  might not be the same, they are DIFFERENT (UNKNOWN_RELATION on the
  aggregate). A false non-match costs an unnecessary retry; a false
  match can accept a bad candidate.
- Multiplicity counts (the s27-44 multiset doctrine, generalized): a
  candidate that adds a SECOND occurrence of an identical pre-existing
  message introduced a diagnostic.
- Outcome-level evidence is honest about its strength:
  NO_NEW_REGRESSION is weaker than VALIDATED_PASS and never pretends
  a broken baseline means the candidate passed.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from dataclasses import dataclass, field, replace
from enum import Enum


# ---------------------------------------------------------------------------
# P22: the typed evidence
# ---------------------------------------------------------------------------

class ValidatorOutcome(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"


class ValidationConclusion(str, Enum):
    """P26's acceptance-evidence vocabulary (computed purely here; the
    acceptance layer consults, never rewrites)."""

    VALIDATED_PASS = "VALIDATED_PASS"
    NO_NEW_REGRESSION = "NO_NEW_REGRESSION"
    CANDIDATE_REGRESSION = "CANDIDATE_REGRESSION"
    VALIDATION_UNKNOWN = "VALIDATION_UNKNOWN"


class Relation(str, Enum):
    """P25's per-diagnostic delta state.

    Identity (the fingerprint) and STATE (effective severity) are split
    (S29-234, amending the S29-232 adaptation): the same diagnostic
    crossing a nonfatal->fatal boundary is NOT persistent — it is
    ESCALATED, causal worsening that prevents NO_NEW_REGRESSION. A
    fatal->nonfatal crossing is DEESCALATED: improvement, distinct from
    RESOLVED (the diagnostic still exists)."""

    NEW = "NEW"
    PERSISTENT = "PERSISTENT"
    RESOLVED = "RESOLVED"
    ESCALATED = "ESCALATED"
    DEESCALATED = "DEESCALATED"
    UNKNOWN_RELATION = "UNKNOWN_RELATION"


#: Diagnostic roles (S29-234): root causes drive repair prompts, progress
#: measurement, cluster generation, and retry decisions; derivatives
#: (make/ninja/cmake target-failed and build-driver summaries) stay in the
#: audit but are never independent repair objectives. Unknown stays
#: unclassified rather than guessed.
ROLE_ROOT = "root_cause"
ROLE_DERIVATIVE = "derivative"

_ROOT_TOOLS = {"rustc", "cargo", "gcc", "clang", "cc", "linker", "ld",
               "pytest"}
_DRIVER_TOOLS = {"make", "cmake", "ninja"}


@dataclass(frozen=True)
class Diagnostic:
    """One diagnostic from one validator run.

    ``line``/``col`` are SUPPORTING metadata — never part of identity.
    ``path`` is the NORMALIZED repo-relative path (see normalize_path);
    ``symbol`` is the referenced/missing/duplicate entity or the test
    node id, best-effort extracted; ``code`` is the tool's diagnostic
    code (E0432, C2065, ...) or None when the tool has none.
    """

    tool: str                      # "rustc" | "gcc" | "linker" | "pytest" | ...
    message: str                   # normalized (position prefix stripped)
    code: str | None = None
    symbol: str | None = None
    path: str | None = None
    line: int | None = None
    col: int | None = None
    severity: str = "error"        # "error" | "warning"
    failure_class: str | None = None   # missing_symbol | duplicate_symbol | ...
    # ROOT_CAUSE vs DERIVATIVE (build-driver summaries) vs None
    # (unclassified): identity excludes this — it is state, and the
    # full set stays in the audit regardless of role.
    role: str | None = None


@dataclass(frozen=True)
class ValidationEvidence:
    """One validator's result against one tree — the dV operand."""

    validator: str                 # validator identity ("pre_continue", ...)
    command: str
    outcome: ValidatorOutcome
    diagnostics: tuple[Diagnostic, ...] = ()
    tree_oid: str | None = None    # the tree the validation ran against
    toolchain: str | None = None   # toolchain fingerprint (rustc/gcc --version)
    timed_out: bool = False
    infra_failure: bool = False    # missing tool / OOM / env noise, NOT the tree
    command_fingerprint: str = ""

    def __post_init__(self) -> None:
        if not self.command_fingerprint:
            object.__setattr__(self, "command_fingerprint",
                               command_fingerprint(self.validator, self.command))


def command_fingerprint(validator: str, command: str) -> str:
    """P22: a stable identity for WHAT ran (the draft's validator
    configuration + command component of the cache key)."""
    from capybase.carrier import carrier_key
    return hashlib.sha256(
        carrier_key(f"{validator}\x00{command}")).hexdigest()[:16]


# ---------------------------------------------------------------------------
# P23: normalization — paths, positions, messages
# ---------------------------------------------------------------------------

#: A scratch/temp artifact path (standalone compiles write their own
#: temp files; baseline-vs-candidate comparison must not see them). Both
#: scratch roots: /tmp, and /var/tmp where a disk-backed TMPDIR puts them.
_TMP_PATH_RE = re.compile(r"/(?:var/)?tmp/\S+")


def normalize_path(path: str | None, roots: tuple[str, ...] = ()) -> str | None:
    """Repo-relative, worktree-independent path — or None.

    Strips any of ``roots`` (absolute prefixes: the repo root, the
    candidate scratch worktree, the session dir) so semantically
    identical diagnostics from different materializations compare
    equal; LEXICALLY RESOLVES ``.``/``..`` segments (P52: cmake build
    mirrors emit ``build/src/../../..`` chains that refer to the
    source file — after the root strip the chain collapses to the
    canonical repo-relative form); masks temp scratch paths as <tmp> —
    AFTER the root strip, because candidate worktrees themselves live
    under the worktree root (TMPDIR-honored — /tmp or /var/tmp under
    redirected runs, the AGENTS.md law; RR51-09) and must normalize to
    repo-relative, not to <tmp>. A
    path that escapes every known root keeps its leading ``..``
    segments (visible and conservative: it will not match a canonical
    source path).
    """
    if not path:
        return None
    import posixpath

    p = path.replace("\\", "/").strip()
    for root in roots:
        r = root.replace("\\", "/").rstrip("/") + "/"
        if p.startswith(r):
            p = p[len(r):]
            break
    p = posixpath.normpath(p)
    p = _TMP_PATH_RE.sub("<tmp>", p)
    if p.startswith("<tmp>"):
        return p
    while p.startswith("./"):
        p = p[2:]                     # a current-dir prefix is noise;
    return p or None                  # a leading '..' is an ESCAPE
    # indicator and must survive (conservative: it will not match a
    # canonical source path)


def resolve_dotdot_path(path: str | None,
                        known_files) -> str | None:
    """The S29-302 Gate B defect class (b): a diagnostic emitted from
    INSIDE a build directory carries gate-cwd-relative ../-runs
    (../../../src/x.cpp). Consuming the leading ../-chain leaves a
    path that may name a KNOWN repo file exactly — resolve it; any
    ambiguity (no exact known-file hit) keeps the ORIGINAL (the
    safe-direction doctrine: a false non-match costs a mapping, a
    false match mutates the wrong file)."""
    if not path:
        return None
    p = path.replace("\\", "/").strip()
    if not p.startswith("../"):
        return path
    rest = p
    while rest.startswith("../"):
        rest = rest[3:]
    if rest and rest in set(known_files or ()):
        return rest
    return path


# RR24-19: the COLUMN group is optional — older GCC, clang without
# caret diagnostics, and most linters emit path:LINE: only, and the
# strict two-group form left the line number BAKED into the
# fingerprint's message identity, so a harmless line shift read as
# RESOLVED+NEW (a false candidate regression). (A Windows drive
# prefix needs no special group: the \S+ path token already spans
# it, probed.)
_POS_PREFIX_RE = re.compile(r"^\S+?:(\d+)(?::(\d+))?: ")
_POS_PATH_ONLY_RE = re.compile(r"^(\S+?):(\d+)(?::(\d+))?: ")


def normalize_message(message: str) -> str:
    """The message BODY: position prefix stripped, whitespace collapsed,
    scratch paths masked. Embedded numbers are deliberately NOT
    stripped (conservative: two diagnostics differing only in an
    embedded number stay DIFFERENT — a false non-match is cheap)."""
    s = _POS_PREFIX_RE.sub("", message.strip())
    s = _TMP_PATH_RE.sub("<tmp>", s)
    return re.sub(r"\s+", " ", s).strip()


def parse_position_prefix(message: str) -> tuple[str | None, int | None, int | None]:
    """(path, line, col) from a leading ``path:line:col:`` prefix, or
    (None, None, None). The caller re-parses the stripped message with
    parse_diagnostics when the tool is unknown."""
    m = _POS_PATH_ONLY_RE.match(message.strip())
    if not m:
        return None, None, None
    return m.group(1), int(m.group(2)), (int(m.group(3))
                                         if m.group(3) else None)


# ---------------------------------------------------------------------------
# P23: per-tool diagnostic parsers (conservative: parse what is certain;
# everything else becomes a generic whole-line diagnostic)
# ---------------------------------------------------------------------------

# RR3-07: the column group is OPTIONAL — older GCC and
# -fno-diagnostics-show-caret emit `path:line: severity: ...`; a
# mandatory column demoted those to derivative noise, losing causal
# root attribution (col 0 = the no-column sentinel downstream).
# RR22-10: a Windows drive prefix (C:\workspace\lib.c:15:2) carries
# a colon the path class refused — every absolute-path diagnostic on a
# Windows build dropped and the parse read a broken build as clean.
# The drive group consumes LETTER+COLON+SLASH (a lone drive colon is
# not a path: a single-letter RELATIVE file a:15:2 keeps its parse —
# the group declines without the slash).
_GCC_DIAG_RE = re.compile(
    r"^(?P<path>(?:[A-Za-z]:[\\/])?[^:\n<][^:\n]*?)"
    r":(?P<line>\d+)(?::(?P<col>\d+))?: "
    r"(?P<sev>fatal error|error|warning|note): (?P<msg>.*)$")
_RUSTC_HEAD_RE = re.compile(
    r"^(?P<sev>error|warning)(?:\[(?P<code>E\d+)\])?: (?P<msg>.*)$")
_RUSTC_SPAN_RE = re.compile(r"^\s*-->\s+(?P<path>\S+):(?P<line>\d+):(?P<col>\d+)")
# RR3-13: no end anchor — GNU ld/lld append trailing context
# ("undefined reference to 'bar' in function 'baz'", "duplicate
# symbol 'foo' in bar.o"); the \s*$ anchors demoted those to
# unparsed noise. The symbol is a WHITESPACE-FREE TOKEN (linkage
# names carry no spaces), so the sym class stops at its natural
# boundary and ANY trailing context is tolerated; the \b after
# the prefix word keeps plural English ("undefined references to")
# from partially matching where the old $ anchor used to refuse.
# RF-06 (review pass): U+2018/U+2019 join both the optional wrapper
# and the sym EXCLUSION set — under a UTF-8 locale the old class
# captured the Unicode quotes INSIDE the symbol (sym='‘foo’').
_LINKER_UNDEF_RE = re.compile(
    r"\b(?:undefined|unresolved)\s+(?:reference|symbol)\b\s*(?:to|:)?\s*"
    r"[`'\"\u2018]?(?P<sym>[^`'\"\u2018\u2019\s]+)[`'\"\u2019]?",
    re.IGNORECASE)
_LINKER_DUP_RE = re.compile(
    r"\bduplicate\s+symbol\b[:\s]+"
    r"[`'\"\u2018]?(?P<sym>[^`'\"\u2018\u2019\s]+)[`'\"\u2019]?",
    re.IGNORECASE)


def linker_undefined_symbols(line: str) -> list[str]:
    """The symbols a linker diagnostic reports undefined or duplicate.

    THE ONE WORDING for the linker's lines, read by every seat that
    classifies build output. A linker line carries neither the word
    ``error`` nor a ``file:line:col`` location::

        /usr/bin/ld: main.o: in function 'main': undefined reference to 'helper'

    so a filter keyed on either dropped it, and a merge that removed a
    definition while the other side kept its call failed only at link
    time and read as infrastructure. Returns the symbols (empty when the
    line is not a linker diagnostic), so a caller can tell a missing
    DEFINITION the merge dropped from a dependency the tree never had."""
    if not line:
        return []
    out = [m.group("sym") for m in _LINKER_UNDEF_RE.finditer(line)]
    out += [m.group("sym") for m in _LINKER_DUP_RE.finditer(line)]
    return out
_PYTEST_RES_RE = re.compile(
    # RR21-18: the node may carry SPACES — pytest embeds
    # parameterized ids verbatim (test_x[case 1 - basic]), and the
    # old \S+ stopped at the first whitespace so the whole line
    # failed to match and the failure was silently DROPPED (a
    # regressing candidate read as clean). Lazy node + the same
    # ' - ' message separator; a node with no separator takes the
    # whole rest of the line.
    r"^(?P<sev>FAILED|ERROR)\s+(?P<node>.+?)(?:\s+-\s+(?P<msg>.*))?$")

_BACKTICK_RE = re.compile(r"`([^`]+)`")
# gcc/clang under a UTF-8 locale quote entities with U+2018/U+2019
_SQUOTE_RE = re.compile(r"['\u2018]([^'\u2019]{1,80})['\u2019]")

#: A python-runtime exception line (the gate's PRIMARY failure — a
#: root cause, not driver fallout): "AttributeError: ..." etc.
_EXC_RE = re.compile(
    r"^[A-Za-z_][\w.]*(?:Error|Exception|Warning)\b[:\s]")
#: The traceback position line preceding it (context, never a
#: diagnostic itself).
_PY_FILE_RE = re.compile(r'^\s*File "([^"]+)", line (\d+)')
#: Member-access failure shapes — the MISSING member is the subject.
#: gcc says "has no member named 'x'" (the ``named`` token is part of
#: the phrase; without it the identifier grab catches ``named`` itself).
_MEMBER_MISSING_RE = re.compile(
    r"(?:no attribute|has no member(?:\s+named)?|no member(?:\s+named)?"
    r"|undeclared)"
    r"\s+[`'\"\u2018]?([A-Za-z_]\w*)")


def _first_symbol(msg: str) -> str | None:
    """Best-effort first quoted entity — an IDENTITY component when
    present (the draft's referenced symbol/entity). rustc speaks in
    backticks; gcc/clang in single quotes."""
    m = _BACKTICK_RE.search(msg) or _SQUOTE_RE.search(msg)
    return m.group(1) if m else None


def _rustc_head_counts(m: "re.Match | None", *,
                       include_warnings: bool = False) -> bool:
    """Does this rustc/cargo head line become a Diagnostic under
    :func:`parse_rustc_diagnostics`? The rustc family's mirror of
    ``_gcc_head_counts``: THE ONE PREDICATE for the parser's admission
    and ``parse_build_output``'s length-parity. A WARNING head counts
    only when the caller asks."""
    if not m:
        return False
    return m.group("sev") != "warning" or include_warnings


def parse_rustc_diagnostics(text: str, roots: tuple[str, ...] = (),
                            *,
                            include_warnings: bool = False) -> list[Diagnostic]:
    """rustc: ``error[E0432]: header`` + the following ``--> path:line:col``
    primary span — which arrives AFTER the header, so it retro-attaches
    to the last span-less diagnostic. Notes/labels attach to nothing.
    cargo's own heads share the shape, its patch note among them.

    ``include_warnings`` (default False — TRIAL-R102-c): a WARNING head
    is not a diagnostic for the DELTA. A warning never fails a build,
    yet minted ROLE_ROOT it counted toward ``new``/``root_new`` and
    became a repair objective — the gcc law, which this family was left
    out of. A skipped head is pending no more: its span attaches to
    nothing, least of all the error printed before it."""
    out: list[Diagnostic] = []
    pending: Diagnostic | None = None
    for ln in text.splitlines():
        s = ln.strip()
        m = _RUSTC_SPAN_RE.match(ln)
        if m:
            if pending is not None and pending.path is None:
                out.remove(pending)
                # RR30-48: a SPAN-BEARING diagnostic is never a terminal
                # summary — the prefix match demotes on message CONTENT
                # alone, so a genuine root that starts with the summary
                # phrases (compile_error!("could not compile without the
                # `serde` feature"), "build failed: regenerate vendored
                # tables") vanished from root_new_diagnostics and the
                # gate; attaching the location restores the root role.
                _was_demoted = pending.role == ROLE_DERIVATIVE
                pending = replace(pending,
                                  path=normalize_path(m.group("path"), roots),
                                  line=int(m.group("line")),
                                  col=int(m.group("col")),
                                  role=ROLE_ROOT if _was_demoted
                                  else pending.role)
                out.append(pending)
            continue
        hm = _RUSTC_HEAD_RE.match(s)
        if hm:
            if not _rustc_head_counts(hm,
                                      include_warnings=include_warnings):
                pending = None
                continue
            msg = normalize_message(hm.group("msg"))
            # RR29-03: rustc/cargo's TRAILING SUMMARIES are derivatives
            # of the real diagnostics above them (the S29-234 doctrine:
            # build-driver summaries "stay in the audit but are never
            # independent repair objectives" — the sibling consumer
            # filters them on its own path). Minted ROLE_ROOT they
            # poison the loop: the summaries embed the error COUNT, so
            # an improving candidate (2 errors -> 1) reads as a NEW
            # root diagnostic -> CANDIDATE_REGRESSION on strict
            # improvement, plus a phantom repair objective.
            _msg_raw = hm.group("msg")
            if (_msg_raw.startswith("aborting due to")
                    or _msg_raw.startswith("could not compile")
                    or _msg_raw.startswith("build failed")):
                # RR30-48: the demoted diagnostic stays PENDING — a
                # following span (a compile_error! root that happens
                # to start with a summary phrase) attaches and flips
                # it back to ROLE_ROOT; a true terminal summary has
                # no span and stays derivative either way.
                pending = Diagnostic(
                    tool="rustc", message=msg, code=hm.group("code"),
                    symbol=_first_symbol(msg),
                    severity=hm.group("sev"),
                    role=ROLE_DERIVATIVE)
                out.append(pending)
                continue
            pending = Diagnostic(
                tool="rustc", message=msg, code=hm.group("code"),
                symbol=_first_symbol(msg),
                severity=hm.group("sev"), role=ROLE_ROOT)
            out.append(pending)
    return out


def parse_gcc_diagnostics(text: str, roots: tuple[str, ...] = ()) -> list[Diagnostic]:
    """gcc/clang: ``path:line:col: severity: message``. ``note:`` lines
    are supporting detail and never stand alone; neither do
    ``warning:`` lines (TRIAL-R102-c — see :func:`_parse_gcc`)."""
    return _parse_gcc(text, roots, include_warnings=False)


def _gcc_head_counts(m: "re.Match | None", *,
                     include_warnings: bool = False) -> bool:
    """Does this gcc head line become a Diagnostic under
    :func:`parse_gcc_diagnostics`? THE ONE PREDICATE for the parser's
    admission and ``parse_build_output``'s length-parity (the zip of
    parsed diagnostics against head-line indices depends on both sides
    agreeing exactly — RR-F-13). ``m`` is a matched ``_GCC_DIAG_RE``.
    Notes never count; warnings count only when the caller asks."""
    if not m:
        return False
    sev = m.group("sev")
    if sev == "note":
        return False
    return sev != "warning" or include_warnings


def _parse_gcc(text: str, roots: tuple[str, ...], *,
               include_warnings: bool) -> list[Diagnostic]:
    """The one gcc/clang head parser. WARNING heads are excluded by
    default (TRIAL-R102-c, duckdb-0199): a warning never fails a
    build, yet as a ROLE_ROOT diagnostic it counted toward the causal
    delta's ``new``/``root_new`` — four -Wdeprecated-declarations lines
    in an unrelated file became phantom repair objectives and armed
    the authority override. ``include_warnings=True`` is for the
    OUTCOME-level consumer only (``_causal_outcome``'s dominance test:
    a located warning is still evidence the gate reached source).
    -Werror PROMOTIONS print as ``error:`` and always parse — a build
    failure stays a diagnostic whatever this switch says."""
    out: list[Diagnostic] = []
    for ln in text.splitlines():
        m = _GCC_DIAG_RE.match(ln.strip())
        if not m or m.group("sev") == "note":
            continue
        _is_warn = m.group("sev") == "warning"
        if _is_warn and not include_warnings:
            continue
        msg = normalize_message(m.group("msg"))
        out.append(Diagnostic(
            tool="gcc", message=msg,
            symbol=_first_symbol(m.group("msg")),
            path=normalize_path(m.group("path"), roots),
            line=int(m.group("line")),
            col=int(m.group("col") or 0),
            severity="warning" if _is_warn else "error",
            role=ROLE_ROOT))
    return out


def parse_linker_diagnostics(text: str, roots: tuple[str, ...] = ()) -> list[Diagnostic]:
    """ld/clang-linker: undefined/duplicate references. The SYMBOL is
    the identity's core (missing foo vs missing bar are DIFFERENT); the
    message is CANONICAL — the ld prefix carries object-file offsets
    that vary per build and must not split identical missing symbols."""
    out: list[Diagnostic] = []
    for ln in text.splitlines():
        s = ln.strip()
        um = _LINKER_UNDEF_RE.search(s)
        if um:
            sym = um.group("sym").strip()
            out.append(Diagnostic(
                tool="linker",
                message=f"undefined reference to `{sym}`",
                symbol=sym,
                failure_class="missing_symbol", role=ROLE_ROOT))
            continue
        dm = _LINKER_DUP_RE.search(s)
        if dm:
            sym = dm.group("sym").strip()
            out.append(Diagnostic(
                tool="linker",
                message=f"duplicate symbol `{sym}`",
                symbol=sym,
                failure_class="duplicate_symbol", role=ROLE_ROOT))
    return out


def parse_pytest_diagnostics(text: str, roots: tuple[str, ...] = ()) -> list[Diagnostic]:
    """pytest's short summary: ``FAILED node - msg`` / ``ERROR node``.
    The NODE ID is the identity's core (the draft's test/node ID)."""
    out: list[Diagnostic] = []
    for ln in text.splitlines():
        m = _PYTEST_RES_RE.match(ln.strip())
        if not m:
            continue
        node, msg = m.group("node"), m.group("msg")
        # RR21-18 refinement: a parameterized id may itself contain
        # the ' - ' separator (test_x[case 1 - basic]) with NO real
        # message behind it — the lazy split cut the node at the
        # param's own dash. Prefer the first split whose node side
        # has BALANCED brackets (a node id's [param] group is
        # always closed); fall back to the regex's split.
        if msg is not None and node.count("[") > node.count("]"):
            whole = f"{node} - {msg}"
            cut = m.start("msg") - m.start("node")
            k = whole.find(" - ", cut)
            while k != -1:
                cand = whole[:k]
                if cand.count("[") == cand.count("]"):
                    node, msg = cand, whole[k + 3:]
                    break
                k = whole.find(" - ", k + 1)
            else:
                node, msg = whole, ""
        out.append(Diagnostic(
            tool="pytest", message=normalize_message(msg or ""),
            symbol=node,
            failure_class="test_" + m.group("sev").lower(),
            severity="error", role=ROLE_ROOT))
    return out


def parse_diagnostics(text: str, tool: str,
                      roots: tuple[str, ...] = ()) -> list[Diagnostic]:
    """Dispatch by tool family; lines carrying ``error`` that no parser
    claims become generic whole-line diagnostics (conservative: an
    unmatched line compares as itself — never equal to a different
    line)."""
    parsers = {
        "rustc": parse_rustc_diagnostics,
        "cargo": parse_rustc_diagnostics,
        "gcc": parse_gcc_diagnostics,
        "clang": parse_gcc_diagnostics,
        "cc": parse_gcc_diagnostics,
        "linker": parse_linker_diagnostics,
        "ld": parse_linker_diagnostics,
        "pytest": parse_pytest_diagnostics,
    }
    fn = parsers.get(tool)
    if fn is not None:
        out = fn(text, roots)
        if out:
            return out
    # generic fallback: every line containing "error" is one diagnostic.
    # Role: build-driver output (make/ninja/cmake) is DERIVATIVE — target-
    # failed/subcommand-failed summaries are fallout of a root cause, never
    # independent repair objectives; unknown drivers stay unclassified.
    out = []
    for ln in text.splitlines():
        if "error" in ln.lower():
            path, line, col = parse_position_prefix(ln)
            out.append(Diagnostic(
                tool=tool, message=normalize_message(ln),
                path=normalize_path(path, roots), line=line, col=col,
                role=ROLE_DERIVATIVE if tool in _DRIVER_TOOLS else None))
    return out


# ---------------------------------------------------------------------------
# P23: the fingerprint — identity WITHOUT line numbers
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DiagnosticFingerprint:
    """The diagnostic's identity: everything EXCEPT position metadata.
    Two diagnostics match iff their fingerprints match (then the higher
    multiplicity side introduces)."""

    tool: str
    code: str | None
    failure_class: str | None
    symbol: str | None
    message: str
    path: str | None

    @classmethod
    def of(cls, d: Diagnostic, roots: tuple[str, ...] = ()) -> "DiagnosticFingerprint":
        msg = normalize_message(d.message)
        return cls(
            tool=d.tool, code=d.code, failure_class=d.failure_class,
            symbol=d.symbol if d.symbol is not None else _first_symbol(msg),
            message=msg,
            path=normalize_path(d.path, roots))

    @property
    def line_free_key(self) -> tuple:
        return (self.tool, self.code, self.failure_class, self.symbol,
                self.message, self.path)


def fingerprint_counts(diags: tuple[Diagnostic, ...] | list[Diagnostic],
                       roots: tuple[str, ...] = ()) -> Counter:
    """Multiplicity-counting fingerprints (the s27-44 multiset doctrine,
    generalized to every validator)."""
    return Counter(DiagnosticFingerprint.of(d, roots)
                   for d in diags)


# ---------------------------------------------------------------------------
# P24: the lazy counterfactual baseline's cache identity
# ---------------------------------------------------------------------------

def baseline_cache_key(tree_oid: str, validator: str, command: str,
                       toolchain: str | None,
                       env: dict[str, str] | None = None) -> str:
    """The draft's cache identity: target tree + validator config +
    command + relevant environment + toolchain fingerprint. A different
    toolchain (or relevant env) MUST miss the cache."""
    # RR19-05: key and value are SEPARATE parts — the old
    # 'f"{k}={v}"' collapsed the boundary ('CFLAGS=-DOPT=1' from
    # both {'CFLAGS': '-DOPT=1'} and {'CFLAGS=-DOPT': '1'}) and
    # differing environments shared a cache key (a false baseline
    # hit, P24's MUST-miss broken). NUL never occurs in a real env
    # name or value (execve semantics), so the \x00 framing is
    # injective here.
    from capybase.carrier import carrier_key
    parts = [tree_oid, validator, command, toolchain or ""]
    for k in sorted((env or {}).items()):
        parts.extend((str(k[0]), str(k[1])))
    return hashlib.sha256(carrier_key("\x00".join(parts))).hexdigest()


# ---------------------------------------------------------------------------
# P25 + P26: the delta classifier and the conclusion
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DiagnosticDelta:
    relation: Relation
    fingerprint: DiagnosticFingerprint
    candidate_count: int
    baseline_count: int


@dataclass
class DeltaReport:
    conclusion: ValidationConclusion
    deltas: list[DiagnosticDelta] = field(default_factory=list)
    new_diagnostics: list[Diagnostic] = field(default_factory=list)  # P27's input
    # TRIAL-R43 IC12b: NEW diagnostics in files the session never wrote
    # (the baseline could not reach them) — excluded from the repair feed
    tree_owned: int = 0
    tree_owned_paths: list = field(default_factory=list)
    persistent: int = 0
    resolved: int = 0
    escalated: int = 0      # nonfatal -> fatal crossings (causal worsening)
    deescalated: int = 0    # fatal -> nonfatal crossings (improvement)
    unknown_relations: int = 0
    note: str = ""

    @property
    def improved(self) -> bool:
        return self.resolved > 0 or self.deescalated > 0

    @property
    def new_families(self) -> list:
        """The NEW diagnostics grouped into families (P53): one root
        plus its driver fallout is ONE repair objective — the unit for
        counting, prompts, and progress."""
        return build_families(self.new_diagnostics)

    @property
    def root_new_diagnostics(self) -> list:
        """The repair signal (S29-234): NEW diagnostics classified as
        root causes. Derivatives (build-driver summaries) and
        unclassified diagnostics stay in ``new_diagnostics``/the audit
        but never become independent repair objectives — else a progress
        metric can improve merely because wrapper output changed."""
        return [d for d in self.new_diagnostics if d.role == ROLE_ROOT]


def effective_severity(d: Diagnostic) -> str:
    """The execution-relevant state: fatal (errors, failed tests, linker
    failures) vs nonfatal (warnings). The severity->state collapse is
    where the S29-232 adaptation is corrected (S29-234): a warning that
    becomes an error is observable behavior — warning->build-breaking
    crosses an execution-relevant boundary even when the text is
    identical."""
    return "nonfatal" if d.severity == "warning" else "fatal"


def _state_counts(diags, roots) -> dict:
    """identity -> {fatal: n, nonfatal: n, total: n} — the STATE multiset
    beside the identity multiset."""
    states: dict = {}
    for d in diags:
        fp = DiagnosticFingerprint.of(d, roots)
        st = states.setdefault(fp, {"fatal": 0, "nonfatal": 0, "total": 0})
        st[effective_severity(d)] += 1
        st["total"] += 1
    return states


def _baseline_diagnostics(baseline: ValidationEvidence | None) -> tuple[Diagnostic, ...]:
    """The baseline's diagnostic SET. A PASS outcome carries its parsed
    diagnostics (warnings on a passing run are exactly the nonfatal
    baseline state the ESCALATED comparison needs); an UNKNOWN outcome
    proves nothing (None sentinel)."""
    if baseline is None:
        return ()
    return baseline.diagnostics


def _root_diags(diags) -> tuple:
    """RR29-03: ROLE_ROOT diagnostics only — derivatives (rustc/cargo
    trailing summaries) never participate in the delta arithmetic:
    their messages embed the error COUNT, so an improving candidate
    (2 errors -> 1) manufactured a NEW diagnostic fingerprint and
    read as CANDIDATE_REGRESSION on strict improvement."""
    return tuple(d for d in (diags or ())
                 if getattr(d, "role", None) != ROLE_DERIVATIVE)


def classify_delta(baseline: ValidationEvidence | None,
                   candidate: ValidationEvidence,
                   roots: tuple[str, ...] = (),
                   owned_paths: tuple[str, ...] = ()) -> DeltaReport:
    """The dV classifier — conservative in the safe direction.

    UNKNOWN handling is outcome-first: a candidate that could not run
    (timeout/infra) is classified by the BASELINE's outcome (a timeout
    on a passing baseline is candidate-side evidence; anything else is
    VALIDATION_UNKNOWN). Diagnostic-level relations are only claimed
    when BOTH sides actually ran.
    """
    rep = DeltaReport(conclusion=ValidationConclusion.VALIDATION_UNKNOWN)

    # --- candidate UNKNOWN: outcome-level only, no diagnostic claims ---
    if candidate.outcome is ValidatorOutcome.UNKNOWN:
        if candidate.timed_out and not candidate.infra_failure \
                and baseline is not None \
                and baseline.outcome is ValidatorOutcome.PASS:
            # the draft's table: baseline passes + candidate timeout
            # under the same budget = candidate-side failure
            rep.conclusion = ValidationConclusion.CANDIDATE_REGRESSION
            rep.note = "candidate timed out; the same validator passed the baseline"
        else:
            rep.conclusion = ValidationConclusion.VALIDATION_UNKNOWN
            rep.unknown_relations = 1
            rep.note = "candidate validation could not run"
        return rep

    # --- candidate PASS: validated pass; baseline failures RESOLVED or
    # --- DEESCALATED (fatal -> nonfatal: the diagnostic still exists) ---
    if candidate.outcome is ValidatorOutcome.PASS:
        rep.conclusion = ValidationConclusion.VALIDATED_PASS
        if baseline is not None and baseline.outcome is ValidatorOutcome.FAIL:
            cand_fps = {DiagnosticFingerprint.of(d, roots)
                        for d in candidate.diagnostics}
            for fp, n in fingerprint_counts(baseline.diagnostics, roots).items():
                if fp in cand_fps:
                    rep.deltas.append(DiagnosticDelta(
                        Relation.DEESCALATED, fp, 0, n))
                    rep.deescalated += n
                else:
                    rep.deltas.append(DiagnosticDelta(
                        Relation.RESOLVED, fp, 0, n))
                    rep.resolved += n
            if rep.resolved or rep.deescalated:
                rep.note = "candidate fixed or de-escalated pre-existing failure(s)"
        return rep

    # --- candidate FAIL: the diagnostic-level delta ---
    cand_fail = candidate.outcome is ValidatorOutcome.FAIL
    if not cand_fail:  # unreachable; guard for type-narrowing
        rep.conclusion = ValidationConclusion.VALIDATION_UNKNOWN
        return rep

    base = baseline if (baseline is not None
                        and baseline.outcome is not ValidatorOutcome.UNKNOWN) else None
    if base is not None and base.outcome is ValidatorOutcome.FAIL \
            and not base.diagnostics:
        # a failing baseline whose diagnostics we could not parse:
        # candidate diagnostics cannot be proven new — UNKNOWN (conservative)
        base = None
        rep.note = "baseline failed but yielded no comparable diagnostics"
    cand_counts = fingerprint_counts(candidate.diagnostics, roots)
    if base is None:
        rep.conclusion = ValidationConclusion.VALIDATION_UNKNOWN
        for fp, n in cand_counts.items():
            rep.deltas.append(DiagnosticDelta(Relation.UNKNOWN_RELATION, fp, n, 0))
            rep.unknown_relations += n
        if not cand_counts:
            rep.note = "candidate failed without parseable diagnostics; no baseline evidence"
        return rep

    base_states = _state_counts(_baseline_diagnostics(base), roots)
    if not cand_counts:
        # a failure with NO parseable diagnostics: outcome-level evidence.
        # On a PASSING baseline the failure itself is candidate-caused
        # (the draft's timeout row, generalized to any unexplained
        # failure); on a failing baseline there is nothing new to claim.
        if base.outcome is ValidatorOutcome.PASS:
            rep.conclusion = ValidationConclusion.CANDIDATE_REGRESSION
            rep.note = ("the candidate failed a validator the baseline "
                        "passed; no parseable diagnostics")
        else:
            rep.conclusion = ValidationConclusion.NO_NEW_REGRESSION
        return rep
    cand_states = _state_counts(candidate.diagnostics, roots)
    new_fps: set[DiagnosticFingerprint] = set()
    escalated_fps: set[DiagnosticFingerprint] = set()
    for fp in set(cand_states) | set(base_states):
        cs, bs = cand_states.get(fp, {"fatal": 0, "nonfatal": 0, "total": 0}), \
            base_states.get(fp, {"fatal": 0, "nonfatal": 0, "total": 0})
        # STATE comparison beside identity: a nonfatal->fatal crossing of
        # the SAME diagnostic is ESCALATED (causal worsening — it prevents
        # NO_NEW_REGRESSION); fatal->nonfatal is DEESCALATED (improvement);
        # added/removed occurrences remain NEW/RESOLVED. RR-N-41 — A
        # CROSSING NEEDS A POOL TO CROSS: escalations are bounded by the
        # baseline's nonfatal occurrences, deescalations by the
        # candidate's — a same-severity ADDITION is NEW (never also
        # ESCALATED), a full REMOVAL is RESOLVED (never also DEESCALATED),
        # and the surviving min(total) occurrences stay PERSISTENT.
        escalate = min(bs["nonfatal"], max(0, cs["fatal"] - bs["fatal"]))
        deescalate = min(cs["nonfatal"], max(0, bs["fatal"] - cs["fatal"]))
        new = max(0, cs["total"] - bs["total"])
        resolved = max(0, bs["total"] - cs["total"])
        if escalate:
            rep.deltas.append(DiagnosticDelta(Relation.ESCALATED, fp,
                                              cs["fatal"], bs["fatal"]))
            rep.escalated += escalate
            # RR-F-13: an escalation is repair feedback too — a pure
            # warning->fatal crossing added NOTHING to new_fps, leaving
            # new_diagnostics empty and sending the repair loop a blank
            # diagnostic string.
            escalated_fps.add(fp)
        if deescalate:
            rep.deltas.append(DiagnosticDelta(Relation.DEESCALATED, fp,
                                              cs["fatal"], bs["fatal"]))
            rep.deescalated += deescalate
        if new:
            rep.deltas.append(DiagnosticDelta(Relation.NEW, fp,
                                              cs["total"], bs["total"]))
            new_fps.add(fp)
        if resolved:
            rep.deltas.append(DiagnosticDelta(Relation.RESOLVED, fp,
                                              cs["total"], bs["total"]))
            rep.resolved += resolved
        persistent = min(cs["total"], bs["total"]) - escalate - deescalate
        if persistent > 0:
            rep.deltas.append(DiagnosticDelta(Relation.PERSISTENT, fp,
                                              cs["total"], bs["total"]))
            rep.persistent += persistent
    # P27's input: every candidate occurrence of a NEW fingerprint, and
    # the FATAL occurrences of purely-ESCALATED ones (RR-F-13 — the
    # crossing's own evidence rides; nonfatal twins of an escalated fp
    # stay out, they were the baseline's).
    def _repair_relevant(d: Diagnostic) -> bool:
        fp = DiagnosticFingerprint.of(d, roots)
        if fp in new_fps:
            return True
        return fp in escalated_fps and effective_severity(d) == "fatal"

    rep.new_diagnostics = [d for d in candidate.diagnostics
                           if _repair_relevant(d)]
    # TRIAL-R43 IC12b: a NEW diagnostic in a file the session never
    # wrote is TREE-OWNED, not candidate-introduced — the marker-bearing
    # baseline cannot compile far enough to reach it, so it reads NEW
    # for EVERY candidate (duckdb-0127: parser.cpp:283's GetTokenizer,
    # the PICK's own breakage, drove causal repair rounds renaming a
    # symbol in a file the merge never touched). The conclusion stays
    # outcome-first; the REPAIR feed (new_diagnostics and everything
    # derived from it — families, root_new, the authority override)
    # only carries files the session owns. A pathless diagnostic stays
    # (unattributable); owned_paths empty keeps today's behavior.
    _owned = ()
    if owned_paths and baseline is not None \
            and baseline.outcome is ValidatorOutcome.FAIL:
        # ... and only a FAILING baseline can be blind, and only when it
        # died INSIDE the session's own files: a baseline that PASSED
        # ran the validator over every file, so a NEW diagnostic
        # anywhere is genuinely candidate-caused (the p38 class — a
        # rename propagated into a CALLER file the session never wrote;
        # repairing it is the causal loop's whole job), and a baseline
        # that failed in an UNOWNED file ran past that file too (p39a:
        # the compound gate's flag.txt failure — caller.py before it was
        # honestly evaluated). The blind class is the marker-bearing
        # stop: every baseline diagnostic sits in a file the session
        # owns, and nothing after them was ever compiled (0127:
        # parser.cpp behind the markers). Owned paths may arrive
        # ABSOLUTE (worktree-anchored); the diagnostics are
        # normalize_path'd — relativize both sides, and fall back to a
        # TAIL match (a false-own only keeps a diagnostic in the feed —
        # today's behavior — while a false tree-own STARVES the loop).
        _owned = tuple(
            (normalize_path(p, roots) or p).rstrip("/")  # type: ignore[union-attr]
            for p in owned_paths if p)

        def _is_owned(p: str | None) -> bool:
            q = (p or "").rstrip("/")
            if not q:
                return False       # unattributable — cannot prove blindness
            return any(q == o or q.startswith(o + "/")
                       or o.endswith("/" + q) for o in _owned)

        # RR43-01 (RF-888): the gate reads the ROLE-FILTERED baseline —
        # the raw list carries the pathless DERIVATIVE-role driver
        # summaries (`make[2]: *** [src/...] Error 1`) that EVERY
        # make/ninja/cmake build emits, so one summary vetoed _owned
        # and the whole classification silently never fired for its
        # target population (duckdb-0127 is a cmake/make build: its
        # baseline NECESSARILY carries driver summaries — the claimed
        # protection did not exist where it was aimed).
        _base_roots = _root_diags(baseline.diagnostics)
        if not _base_roots or not all(
                _is_owned(d.path) for d in _base_roots):
            _owned = ()
    if _owned:
        # RR44-05 (RF-909, the report-consistency law): tree-own is an
        # AUDIT ANNOTATION, never a feed filter. RR43-02 un-suppressed
        # the CONCLUSION (below) but left the FEED filtering — on the
        # p38 class (every NEW root diagnostic in an UNOWNED file) the
        # report carried conclusion=CANDIDATE_REGRESSION with
        # new_diagnostics=[], root_new_diagnostics=[], new_families=[]
        # (the two are properties over the list): the authority
        # override armed with an empty set, and _try_causal_repair hit
        # `if not roots or not cmd: return False` — a SILENT decline
        # (no journal event, against the house law) on the class the
        # RR43-02 comment itself calls "the causal loop's whole job".
        # The old feed rationale ("the repair loop never chases a file
        # the session cannot write" — 0127's wasted rounds) is
        # superseded by R50-IC1's ONE-CHANCE LAW: an unowned file gets
        # ONE plan, a second touch rejects the whole plan before any
        # write — the churn disease is contained at the plan gate, not
        # by starving the feed (starving it also blinded the p38
        # golden's designed cross-file repair: caller.py is UNOWNED).
        _tree_owned = []
        for d in rep.new_diagnostics:
            _p = (d.path or "").rstrip("/")
            if (_p and not any(_p == o or _p.startswith(o + "/")
                               or o.endswith("/" + _p) for o in _owned)):
                _tree_owned.append(d)
        rep.tree_owned = len(_tree_owned)
        rep.tree_owned_paths = sorted({d.path or "?" for d in _tree_owned})
        # RR43-02 (RF-888): the tree-own arm NO LONGER suppresses the
        # CONCLUSION. The old branding half excluded tree-owned
        # fingerprints from CANDIDATE_REGRESSION on the inference "the
        # baseline never reached the unowned file" — unsound for
        # multi-TU builds: a baseline that failed in an OWNED file
        # proves the unowned translation units were CLEAN (make
        # continues past a failed TU), not UNREACHED, so a NEW
        # diagnostic in an unowned file is attributable regression
        # evidence (the p38 class — a rename in an owned header
        # breaking an unowned includer — the causal loop's whole job)
        # and was re-branded NO_NEW_REGRESSION, upgrading the gate to a
        # pass. Tree-own requires UNREACHED proof; without it the
        # unowned NEW diagnostic stays in the conclusion's evidence.
        _tree_owned_fps: set = set()
    else:
        _tree_owned_fps = set()

    # RR29-03: the CONCLUSION keys on ROOT fingerprints only — the
    # audit fields above (new_diagnostics, the families with their
    # riding derivatives) keep everything, but a purely-DERIVATIVE new
    # fingerprint (rustc's trailing "aborting due to N" — the message
    # embeds the error COUNT, so an improving candidate 2->1 always
    # mints one) must never brand the candidate a regression.
    _cand_root_fps = {DiagnosticFingerprint.of(d, roots)
                      for d in _root_diags(candidate.diagnostics)}
    if any(dd.relation in (Relation.NEW, Relation.ESCALATED)
           and dd.fingerprint in _cand_root_fps
           and dd.fingerprint not in _tree_owned_fps
           for dd in rep.deltas):
        rep.conclusion = ValidationConclusion.CANDIDATE_REGRESSION
    elif (cand_counts
              and base.outcome is ValidatorOutcome.PASS):
        # RR31-28: the arm's gate is NO NEW ROOT FINGERPRINTS, not
        # the absence of all root fingerprints — the first arm above
        # already brands NEW/ESCALATED root fps, so reaching here
        # means none exist. The old `not _cand_root_fps` gate let
        # ANY root-role diagnostic defeat the arm, including a
        # PRE-EXISTING warning the baseline also carried (gcc/rustc
        # heads mint warnings ROLE_ROOT): the candidate FAILED a
        # validator the baseline PASSED with its only parseable NEW
        # evidence demoted to derivative-role — and having MORE
        # (unattributable) evidence yielded the SOFTER verdict
        # (NO_NEW_REGRESSION): evidence quantity inverting the
        # outcome-first conclusion.
        # RR30-48: OUTCOME-AWARE — the candidate FAILED a validator the
        # baseline PASSED, and its only parseable new evidence is
        # derivative-role (demoted build-driver summaries). The
        # outcome-first rule this function itself encodes ("a failure
        # the baseline passed is candidate-caused") must not be
        # bypassed by role demotion: counts and deltas iterate ALL
        # diagnostics with no role filter, so the demoted fingerprint
        # kept cand_counts non-empty and skipped the not-cand_counts
        # arm — a genuinely broken build passed the gate as
        # "introduced nothing new".
        rep.conclusion = ValidationConclusion.CANDIDATE_REGRESSION
        rep.note = ("the candidate failed a validator the baseline "
                    "passed and no NEW root-role diagnostic explains "
                    "it; the parseable evidence is persistent or "
                    "derivative-role (unattributed)")
    else:
        rep.conclusion = ValidationConclusion.NO_NEW_REGRESSION
        rep.note = ("the candidate introduced no diagnostic the baseline lacked"
                    if rep.persistent else "")
    return rep


def render_diagnostic(d: Diagnostic) -> str:
    """The human/model-readable line: position when known, then the
    normalized message."""
    pos = f"{d.path}:{d.line}" if d.path and d.line else ""
    if pos and d.col:
        pos += f":{d.col}"
    return f"{pos}: {d.message}" if pos else d.message


def new_diagnostics_only(candidate: ValidationEvidence,
                         delta: DeltaReport,
                         roots: tuple[str, ...] = (),
                         *, roots_only: bool = False) -> str:
    """P27's feedback text: ONLY the new candidate-caused diagnostics.
    Pre-existing baseline failures never reach the model's retry prompt.
    ``roots_only`` (the repair-arc default going forward): ROOT causes
    only — build-driver summaries are fallout, not repair objectives."""
    diags = delta.root_new_diagnostics if roots_only \
        else delta.new_diagnostics
    lines = []
    for d in diags:
        pos = f"{d.path}:{d.line}" if d.path and d.line else ""
        if pos and d.col:
            pos += f":{d.col}"
        lines.append(f"{pos}: {d.message}" if pos else d.message)
    return "\n".join(lines)

# ---------------------------------------------------------------------------
# S29-234: the acceptance-mapping table (adaptation 2's pin) — the ONE
# exhaustive mapping from causal conclusion to permissible acceptance
# behavior. The gate tail is its only enforcer; nothing else interprets
# these states.
# ---------------------------------------------------------------------------

ACCEPTANCE_LIMITS = {
    ValidationConclusion.VALIDATED_PASS:
        "existing normal acceptance",
    ValidationConclusion.NO_NEW_REGRESSION:
        "continue, but weaker evidence (never recorded as a pass)",
    ValidationConclusion.VALIDATION_UNKNOWN:
        "no validation-derived upgrade",
    ValidationConclusion.CANDIDATE_REGRESSION:
        "never accept or promote on this evidence; repair/escalate",
}


def acceptance_limit(conclusion: ValidationConclusion) -> str:
    """The maximum permissible acceptance action for a causal conclusion."""
    return ACCEPTANCE_LIMITS[conclusion]


# ---------------------------------------------------------------------------
# S29-234: the build-output router — content-aware line dispatch so a
# build-driver command's output yields ROOT diagnostics for the genuine
# compiler/linker/test lines and DERIVATIVE diagnostics for the driver's
# own summaries. Each line is claimed by exactly one parser family.
# ---------------------------------------------------------------------------

def parse_build_output(text: str, driver_tool: str = "generic",
                       roots: tuple[str, ...] = (), *,
                       include_warnings: bool = False) -> list:
    """Parse a gate run's output with content priority over the driving
    tool: gcc/rustc/linker/pytest shapes are roots wherever they appear
    (a cmake-driven build still emits real gcc diagnostics); the
    remaining error lines belong to the driver (derivative) or stay
    unclassified. THE OUTPUT ORDER IS THE TEXT ORDER (P53's grouping
    attaches fallout to the failure it follows — bucket concatenation
    would scramble interleaved multi-root builds): each scanned line is
    claimed by exactly one parser family and diagnostics are sorted by
    their source-line index.

    ``include_warnings`` (default False — TRIAL-R102-c): WARNING heads
    are not diagnostics for the DELTA, from gcc, rustc or cargo (cargo's
    patch note is one) — a warning never fails a build and must not
    become a repair objective or mint a CANDIDATE_REGRESSION. The
    outcome-level consumer (the gate's dominance test) passes True: a
    located warning is still evidence the gate reached source. -Werror
    promotions print as ``error:`` and are unaffected either way."""
    scanned: list[tuple[int, str, str]] = []   # (index, bucket, line)
    last_file: tuple[str, int] | None = None
    # RR-F-13: the traceback position captured PER-exc AT SCAN TIME —
    # the old single last_file was read AFTER the loop, stamping every
    # exception with the FINAL File line in the log.
    exc_files: dict[int, tuple[str, int] | None] = {}
    for idx, ln in enumerate(text.splitlines()):
        s = ln.strip()
        fm = _PY_FILE_RE.match(s)
        if fm:
            last_file = (fm.group(1), int(fm.group(2)))
            scanned.append((idx, "pyfile", ln))
            continue
        if _GCC_DIAG_RE.match(s):
            scanned.append((idx, "gcc", ln))
        elif _RUSTC_SPAN_RE.match(ln) or _RUSTC_HEAD_RE.match(s):
            scanned.append((idx, "rustc", ln))
        elif _LINKER_UNDEF_RE.search(s) or _LINKER_DUP_RE.search(s):
            scanned.append((idx, "link", ln))
        elif _PYTEST_RES_RE.match(s):
            scanned.append((idx, "pytest", ln))
        elif _EXC_RE.match(s):
            scanned.append((idx, "exc", ln))
            exc_files[idx] = last_file
        else:
            scanned.append((idx, "rest", ln))

    def _bucket(name: str) -> list[tuple[int, str]]:
        return [(i, ln) for i, b, ln in scanned if b == name]

    diags: list[tuple[int, object]] = []
    gcc = _bucket("gcc")
    if gcc:
        # RR-F-13: pair against NON-NOTE heads only (the parser skips
        # note lines — the old zip paired Diagnostics with note-line
        # indices, scrambling source-line ordering and family grouping;
        # the rustc heads filter, mirrored). Notes remain in the join
        # text so the parser sees full context.
        # TRIAL-R102-c: WARNING heads are filtered here too — the same
        # length-parity law. The parser now drops warnings (they are
        # not repair objectives); a heads list that still counted them
        # would break the zip and re-create RR-F-13's scrambling for
        # every warning-bearing build. The filter is the parser's own
        # predicate, in one place.
        heads = [
            (i, ln) for i, ln in gcc
            if _gcc_head_counts(_GCC_DIAG_RE.match(ln.strip()),
                                include_warnings=include_warnings)]
        ds = _parse_gcc("\n".join(l for _, l in gcc), roots,
                        include_warnings=include_warnings)
        if len(ds) == len(heads):
            for (li, _ln), d in zip(heads, ds):
                diags.append((li, d))
        else:  # structural surprise: order preserved per-head, best effort
            diags.extend((heads[j][0] if j < len(heads) else 10 ** 6, d)
                         for j, d in enumerate(ds))
    rustc = _bucket("rustc")
    if rustc:
        # diagnostics correspond 1:1 to the HEADER lines the parser
        # admits (spans retro-attach). TRIAL-R102-c: a WARNING head is
        # left out here as it is there, by the parser's own predicate —
        # the length-parity law holds for this family too.
        heads = [(i, ln) for i, ln in rustc
                 if _rustc_head_counts(_RUSTC_HEAD_RE.match(ln.strip()),
                                       include_warnings=include_warnings)]
        ds = parse_rustc_diagnostics("\n".join(ln for _, ln in rustc),
                                     roots, include_warnings=include_warnings)
        if len(ds) == len(heads):
            for (li, _ln), d in zip(heads, ds):
                diags.append((li, d))
        else:  # structural surprise: order preserved per-head, best effort
            diags.extend((heads[j][0] if j < len(heads) else 10 ** 6, d)
                         for j, d in enumerate(ds))
    link = _bucket("link")
    if link:
        for (li, _ln), d in zip(
                link, parse_linker_diagnostics(
                    "\n".join(ln for _, ln in link), roots)):
            diags.append((li, d))
    py = _bucket("pytest")
    if py:
        for (li, _ln), d in zip(
                py, parse_pytest_diagnostics(
                    "\n".join(ln for _, ln in py), roots)):
            diags.append((li, d))
    exc = _bucket("exc")
    for li, ln in exc:
        msg = normalize_message(ln)
        mm = _MEMBER_MISSING_RE.search(msg)
        sym = mm.group(1) if mm else _first_symbol(msg)
        # RR-F-13: the position captured at THIS exc's scan time
        _file = exc_files.get(li)
        path = normalize_path(_file[0], roots) if _file else None
        # RR40-01: _EXC_RE matches WARNINGS too (UserWarning,
        # DeprecationWarning, ...) — a third-party warning on stdout
        # is not a fatal root cause; stamping every match
        # severity="error"/ROLE_ROOT made classify_delta read a
        # benign warning as a NEW fatal failure (CANDIDATE_REGRESSION
        # on a passing candidate). Warnings are derivative nonfatals.
        # the class token _EXC_RE itself matched (colon OR whitespace
        # after it — 'RuntimeWarning overflow' carries no colon)
        _is_warning = re.match(
            r"^[A-Za-z_][\w.]*Warning\b", ln.strip()) is not None
        diags.append((li, Diagnostic(
            tool="runtime", message=msg, symbol=sym, path=path,
            line=(_file[1] if _file else None),
            severity=("warning" if _is_warning else "error"),
            role=(ROLE_DERIVATIVE if _is_warning else ROLE_ROOT))))
    for li, b, ln in scanned:
        if b != "rest":
            continue
        if "error" not in ln.lower():
            continue
        path, line, col = parse_position_prefix(ln)
        diags.append((li, Diagnostic(
            tool=driver_tool, message=normalize_message(ln),
            path=normalize_path(path, roots), line=line, col=col,
            role=ROLE_DERIVATIVE if driver_tool in _DRIVER_TOOLS
            else None)))
    diags.sort(key=lambda pair: pair[0])
    return [d for _, d in diags]


# ---------------------------------------------------------------------------
# P52: the conservative build-path canonicalizer — the compile_commands
# half (for copied-into-build files whose paths carry NO ".." chain to
# resolve). Lexical resolution in normalize_path handles the mirror
# chains; this handles the rest, declining to ambiguity.
# ---------------------------------------------------------------------------

def canonicalize_build_path(path: str | None, cc_keys,
                            build_prefixes: tuple[str, ...] = ("build/",),
                            ) -> str | None:
    """Map a diagnostic path living under a known build directory onto
    the canonical source path from the compile_commands index.

    ``cc_keys`` are canonical repo-relative source paths (from
    verification._load_compile_commands' ``file`` fields). Rules, in
    order: exact index hit -> canonical; the path stripped of a build
    prefix matches EXACTLY ONE index key (unique suffix) -> canonical;
    anything ambiguous or unknown returns ``path`` UNCHANGED — never a
    guess among suffix matches (the safe direction: a false non-match
    costs a mapping, a false match can mutate the wrong file).
    """
    if not path:
        return path
    # RR20-59: PREFIX stripping, not SET stripping — lstrip("./")
    # removes any leading chars IN THE SET {'.', '/'}, so
    # '.circleci/config.yml' lost its dot ('circleci/...') and
    # matched nothing (or worse, a same-named suffix); each leading
    # ./ and ../ segment is a well-defined prefix.
    p = path.replace("\\", "/")
    while True:
        if p.startswith("./"):
            p = p[2:]
        elif p.startswith("../"):
            p = p[3:]
        else:
            break
    keys = list(cc_keys)
    if p in keys:
        return p
    if not p.startswith(build_prefixes):
        return path
    stripped = p
    for bp in build_prefixes:
        if p.startswith(bp):
            stripped = p[len(bp):]
            break
    matches = [k for k in keys
               if k == stripped or k.endswith("/" + stripped)]
    if len(matches) == 1:
        return matches[0]
    return path


# ---------------------------------------------------------------------------
# P53 (S29-253's order): diagnostic FAMILIES — one root plus its
# build-driver fallout is ONE repair objective. Roles (S29-234)
# classify; families GROUP. Every diagnostic stays in the audit, but
# counting, repair prompts, and progress treat the family as the unit.
# ---------------------------------------------------------------------------

@dataclass
class DiagnosticFamily:
    family_id: str
    root: Diagnostic | None            # None = unclassified-only family
    derivatives: list = field(default_factory=list)

    @property
    def size(self) -> int:
        # RR20-79: a rootless family (derivative-only or
        # unclassified — build_families' own None-root shapes) has no
        # root to count; the unconditional +1 doubled every one of
        # them in the telemetry (3 unclassified warnings -> sizes
        # [2, 2, 2] — 6 counted for 3 real diagnostics).
        return (1 if self.root is not None else 0) + len(self.derivatives)


def build_families(diags) -> list:
    """Group an output-ordered diagnostic list into families.

    A ROOT diagnostic opens a family; DERIVATIVE diagnostics attach to
    the most recent root (driver summaries follow the failure they
    report); a derivative with no preceding root opens a
    derivative-only family (a driver failing alone IS the failure);
    UNCLASSIFIED diagnostics open standalone families (conservative:
    an error we could not classify keeps its own repair objective).
    """
    families: list[DiagnosticFamily] = []
    current: DiagnosticFamily | None = None
    for d in diags:
        if d.role == ROLE_ROOT:
            current = DiagnosticFamily(
                family_id=f"{d.tool}:{(d.symbol or d.message)[:32]}"
                          f"#{len(families)}",
                root=d)
            families.append(current)
        elif d.role == ROLE_DERIVATIVE:
            if current is not None:
                current.derivatives.append(d)
            else:
                families.append(DiagnosticFamily(
                    family_id=f"derivative:{d.tool}#{len(families)}",
                    root=None, derivatives=[d]))
        else:
            families.append(DiagnosticFamily(
                family_id=f"unclassified:{(d.path or '?')}:"
                          f"{d.line or 0}#{len(families)}",
                root=None, derivatives=[d]))
    return families
