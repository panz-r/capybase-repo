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
    """P25's per-diagnostic delta state."""

    NEW = "NEW"
    PERSISTENT = "PERSISTENT"
    RESOLVED = "RESOLVED"
    UNKNOWN_RELATION = "UNKNOWN_RELATION"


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
    return hashlib.sha256(f"{validator}\x00{command}".encode()).hexdigest()[:16]


# ---------------------------------------------------------------------------
# P23: normalization — paths, positions, messages
# ---------------------------------------------------------------------------

#: A scratch/temp artifact path (standalone compiles write their own
#: temp files; baseline-vs-candidate comparison must not see them).
_TMP_PATH_RE = re.compile(r"/tmp/\S+")


def normalize_path(path: str | None, roots: tuple[str, ...] = ()) -> str | None:
    """Repo-relative, worktree-independent path — or None.

    Strips any of ``roots`` (absolute prefixes: the repo root, the
    candidate scratch worktree, the session dir) so semantically
    identical diagnostics from different materializations compare
    equal; masks /tmp scratch paths as <tmp> — AFTER the root strip,
    because candidate worktrees themselves live under /tmp and must
    normalize to repo-relative, not to <tmp>.
    """
    if not path:
        return None
    p = path.replace("\\", "/").strip()
    for root in roots:
        r = root.replace("\\", "/").rstrip("/") + "/"
        if p.startswith(r):
            p = p[len(r):]
            break
    p = _TMP_PATH_RE.sub("<tmp>", p)
    if p.startswith("<tmp>"):
        return p
    return p.lstrip("./") or None


_POS_PREFIX_RE = re.compile(r"^\S+:(\d+):(\d+): ")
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

_GCC_DIAG_RE = re.compile(
    r"^(?P<path>[^:\n<][^:\n]*?):(?P<line>\d+):(?P<col>\d+): "
    r"(?P<sev>fatal error|error|warning|note): (?P<msg>.*)$")
_RUSTC_HEAD_RE = re.compile(
    r"^(?P<sev>error|warning)(?:\[(?P<code>E\d+)\])?: (?P<msg>.*)$")
_RUSTC_SPAN_RE = re.compile(r"^\s*-->\s+(?P<path>\S+):(?P<line>\d+):(?P<col>\d+)")
_LINKER_UNDEF_RE = re.compile(
    r"\b(?:undefined|unresolved)\s+(?:reference|symbol)\s*(?:to|:)?\s*"
    r"[`'\"]?(?P<sym>[^`'\"]+?)[`'\"]?\s*$",
    re.IGNORECASE)
_LINKER_DUP_RE = re.compile(
    r"\bduplicate\s+symbol[:\s]+[`'\"]?(?P<sym>[^`'\"]+?)[`'\"]?\s*$",
    re.IGNORECASE)
_PYTEST_RES_RE = re.compile(
    r"^(?P<sev>FAILED|ERROR)\s+(?P<node>\S+)(?:\s+-\s+(?P<msg>.*))?$")

_BACKTICK_RE = re.compile(r"`([^`]+)`")
_SQUOTE_RE = re.compile(r"'([^']{1,80})'")


def _first_symbol(msg: str) -> str | None:
    """Best-effort first quoted entity — an IDENTITY component when
    present (the draft's referenced symbol/entity). rustc speaks in
    backticks; gcc/clang in single quotes."""
    m = _BACKTICK_RE.search(msg) or _SQUOTE_RE.search(msg)
    return m.group(1) if m else None


def parse_rustc_diagnostics(text: str, roots: tuple[str, ...] = ()) -> list[Diagnostic]:
    """rustc: ``error[E0432]: header`` + the following ``--> path:line:col``
    primary span — which arrives AFTER the header, so it retro-attaches
    to the last span-less diagnostic. Notes/labels attach to nothing."""
    out: list[Diagnostic] = []
    pending: Diagnostic | None = None
    for ln in text.splitlines():
        s = ln.strip()
        m = _RUSTC_SPAN_RE.match(ln)
        if m:
            if pending is not None and pending.path is None:
                out.remove(pending)
                pending = replace(pending,
                                  path=normalize_path(m.group("path"), roots),
                                  line=int(m.group("line")),
                                  col=int(m.group("col")))
                out.append(pending)
            continue
        hm = _RUSTC_HEAD_RE.match(s)
        if hm:
            msg = normalize_message(hm.group("msg"))
            pending = Diagnostic(
                tool="rustc", message=msg, code=hm.group("code"),
                symbol=_first_symbol(msg),
                severity=hm.group("sev"))
            out.append(pending)
    return out


def parse_gcc_diagnostics(text: str, roots: tuple[str, ...] = ()) -> list[Diagnostic]:
    """gcc/clang: ``path:line:col: severity: message``. ``note:`` lines
    are supporting detail and never stand alone."""
    out: list[Diagnostic] = []
    for ln in text.splitlines():
        m = _GCC_DIAG_RE.match(ln.strip())
        if not m or m.group("sev") == "note":
            continue
        msg = normalize_message(m.group("msg"))
        out.append(Diagnostic(
            tool="gcc", message=msg,
            symbol=_first_symbol(m.group("msg")),
            path=normalize_path(m.group("path"), roots),
            line=int(m.group("line")), col=int(m.group("col")),
            severity="error" if m.group("sev") == "fatal error" or
            m.group("sev") == "error" else "warning"))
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
                failure_class="missing_symbol"))
            continue
        dm = _LINKER_DUP_RE.search(s)
        if dm:
            sym = dm.group("sym").strip()
            out.append(Diagnostic(
                tool="linker",
                message=f"duplicate symbol `{sym}`",
                symbol=sym,
                failure_class="duplicate_symbol"))
    return out


def parse_pytest_diagnostics(text: str, roots: tuple[str, ...] = ()) -> list[Diagnostic]:
    """pytest's short summary: ``FAILED node - msg`` / ``ERROR node``.
    The NODE ID is the identity's core (the draft's test/node ID)."""
    out: list[Diagnostic] = []
    for ln in text.splitlines():
        m = _PYTEST_RES_RE.match(ln.strip())
        if not m:
            continue
        out.append(Diagnostic(
            tool="pytest", message=normalize_message(m.group("msg") or ""),
            symbol=m.group("node"),
            failure_class="test_" + m.group("sev").lower(),
            severity="error"))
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
    # generic fallback: every line containing "error" is one diagnostic
    out = []
    for ln in text.splitlines():
        if "error" in ln.lower():
            path, line, col = parse_position_prefix(ln)
            out.append(Diagnostic(
                tool=tool, message=normalize_message(ln),
                path=normalize_path(path, roots), line=line, col=col))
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
    parts = [tree_oid, validator, command, toolchain or ""]
    for k in sorted((env or {}).items()):
        parts.append(f"{k[0]}={k[1]}")
    return hashlib.sha256("\x00".join(parts).encode()).hexdigest()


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
    persistent: int = 0
    resolved: int = 0
    unknown_relations: int = 0
    note: str = ""

    @property
    def improved(self) -> bool:
        return self.resolved > 0


def _baseline_diagnostics(baseline: ValidationEvidence | None) -> tuple[Diagnostic, ...]:
    """The baseline's diagnostic SET. A PASS outcome is EVIDENCE the set
    is empty (the validator ran and found nothing); an UNKNOWN outcome
    proves nothing (None sentinel)."""
    if baseline is None:
        return ()
    if baseline.outcome is ValidatorOutcome.PASS:
        return ()
    return baseline.diagnostics


def classify_delta(baseline: ValidationEvidence | None,
                   candidate: ValidationEvidence,
                   roots: tuple[str, ...] = ()) -> DeltaReport:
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

    # --- candidate PASS: validated pass; baseline failures RESOLVED ---
    if candidate.outcome is ValidatorOutcome.PASS:
        rep.conclusion = ValidationConclusion.VALIDATED_PASS
        if baseline is not None and baseline.outcome is ValidatorOutcome.FAIL:
            for fp, n in fingerprint_counts(baseline.diagnostics, roots).items():
                rep.deltas.append(DiagnosticDelta(Relation.RESOLVED, fp, 0, n))
                rep.resolved += n
            if rep.resolved:
                rep.note = "candidate fixed pre-existing failure(s)"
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

    base_counts = fingerprint_counts(_baseline_diagnostics(base), roots)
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
    new_fps: set[DiagnosticFingerprint] = set()
    for fp in set(cand_counts) | set(base_counts):
        c, b = cand_counts.get(fp, 0), base_counts.get(fp, 0)
        if c > b:
            rep.deltas.append(DiagnosticDelta(Relation.NEW, fp, c, b))
            new_fps.add(fp)
        elif b > c:
            rep.deltas.append(DiagnosticDelta(Relation.RESOLVED, fp, c, b))
            rep.resolved += b - c
        else:
            rep.deltas.append(DiagnosticDelta(Relation.PERSISTENT, fp, c, b))
            rep.persistent += c
    # P27's input: every candidate occurrence of a NEW fingerprint
    rep.new_diagnostics = [d for d in candidate.diagnostics
                           if DiagnosticFingerprint.of(d, roots) in new_fps]

    if any(dd.relation is Relation.NEW for dd in rep.deltas):
        rep.conclusion = ValidationConclusion.CANDIDATE_REGRESSION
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
                         roots: tuple[str, ...] = ()) -> str:
    """P27's feedback text: ONLY the new candidate-caused diagnostics.
    Pre-existing baseline failures never reach the model's retry prompt."""
    lines = []
    for d in delta.new_diagnostics:
        pos = f"{d.path}:{d.line}" if d.path and d.line else ""
        if pos and d.col:
            pos += f":{d.col}"
        lines.append(f"{pos}: {d.message}" if pos else d.message)
    return "\n".join(lines)
