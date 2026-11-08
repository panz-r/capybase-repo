"""Detect "base operation preserved, value/expression resolved" conflicts.

A merge conflict where both sides preserve the SAME statement shape and only a
value/expression diverged is a **value resolution**: picking either side is a
correct merge, NOT a dropped intent. Examples:

- ``return 'hi'`` (current) vs ``return 'howdy'`` (replayed), base
  ``return 'hello'`` — the ``return`` statement is preserved on both sides; only
  the returned value differs. One ``return`` per branch of control flow can
  execute, so combining the values is rarely meaningful — picking a side is the
  semantically-correct resolution.
- ``a = 5`` (current) vs ``a = f(x) - 2`` (replayed), base ``a = 1`` — both
  sides assign to ``a``; the assignment target (the base operation) is preserved
  and only the RHS expression diverges. Two assignments to the same target in
  sequence don't compose — picking a side is correct.

Without this classification, capybase's ``BothSidesRepresentedValidator`` and
``PreservationHeuristicValidator`` (token-set + verbatim-copy heuristics) flag a
correct one-sided merge as "dropped a side," driving retries and eventual
escalation on a resolution that was already right.

The detection is pure (no I/O, no model). Python uses stdlib ``ast`` (the
established fragment-tolerant parse pattern); Family-A languages use a
leading-keyword + target-equality regex. Never raises — a parse/match failure
returns ``None`` (callers apply their existing heuristics unchanged).
"""

from __future__ import annotations

import ast
import re
import textwrap
from dataclasses import dataclass

from capybase.brace_utils import brackets_balanced


@dataclass(frozen=True)
class ValueResolution:
    """A conflict where the base operation is preserved and a value diverged.

    ``kind`` is ``"return"`` / ``"assignment"`` / ``"augassign"``. ``target`` is
    the assignment target (e.g. ``"a"``, ``"self.x"``; a chained assignment
    carries the full agreed chain, e.g. ``"a = b"`` — RR13-14) for assignments,
    or ``""`` for returns (a return has no target). When present, a one-sided
    merge (picking either side's value) is the correct resolution.
    """

    kind: str
    target: str = ""

    def as_feature(self) -> str:
        """A compact string for the conflict-features spine, or '' for returns."""
        return f"{self.kind}:{self.target}" if self.target else self.kind


# ---------------------------------------------------------------------------
# Python: stdlib ast, fragment-tolerant
# ---------------------------------------------------------------------------


def _safe_parse_fragment(text: str, *, unwrap: bool = True) -> ast.Module | None:
    """Parse a (possibly-indented) Python fragment into a module.

    Tries the text directly, then wraps it in a dummy ``def`` body (after
    dedent) so a bare ``return`` or leading-whitespace fragment parses. Returns
    ``None`` for genuinely malformed input (never raises).

    When ``unwrap`` is True (default), the dummy def is lifted out: the
    returned module's statements are the fragment's real statements (not a
    wrapper ``FunctionDef``). When False, the wrapper module is returned as-is
    so a ``NodeVisitor.generic_visit`` recursion finds nested constructs at any
    depth. The canonical implementation — shared by value_resolution (unwrap)
    and verification's policy-fact extractor (no unwrap). Previously each module
    had its own copy of this logic.
    """
    if not text or not text.strip():
        return None
    try:
        return ast.parse(text)
    except (SyntaxError, ValueError):
        pass
    dedented = textwrap.dedent(text)
    wrapped = "def __py_fragment__():\n" + textwrap.indent(dedented, "    ")
    try:
        mod = ast.parse(wrapped)
    except (SyntaxError, ValueError):
        return None
    if not unwrap:
        return mod
    # Unwrap: the dummy def is the only top-level statement; lift its body into
    # a module so callers see the fragment's real statements.
    if mod.body and isinstance(mod.body[0], ast.FunctionDef):
        body = mod.body[0].body
    else:
        body = mod.body
    return ast.Module(body=list(body), type_ignores=[])


def _single_stmt_leaf(node: ast.stmt) -> "ast.stmt | None":
    """RR11-51: descend to the last leaf ONLY through SINGLE-STATEMENT
    bodies carrying no else/except/finally arms — a multi-statement
    interior means the side carries content beyond the value change (a
    preceding validate_auth(x) vs audit_log(x)), and a one-sided pick
    would silently drop it; an else/handlers/finalbody arm is content a
    pick drops whole. None = the chain is not a pure value shape."""
    cur = node
    while True:
        for _attr in ("orelse", "handlers", "finalbody"):
            if getattr(cur, _attr, None):
                return None
        body = getattr(cur, "body", None)
        if isinstance(body, list):
            if len(body) != 1:
                return None
            cur = body[0]
            continue
        return cur


def _deepest_last_stmt(node: ast.stmt) -> ast.stmt:
    """Descend into a container's body to its last leaf statement.

    A conflict's base side may carry its enclosing signature (e.g. the whole
    ``def greet():\n    return ...`` function) while the current/replayed sides
    are just the hunk interior (``    return ...``). Comparing the function def
    to a bare return would mismatch; we instead compare the function's DEEPEST
    last statement (the return) against the sides' last statement. Returns the
    node unchanged when it has no nested body.
    """
    cur = node
    while True:
        body = getattr(cur, "body", None)
        if isinstance(body, list) and body:
            cur = body[-1]
            continue
        break
    return cur


#: AST nodes whose ``.body`` is GUARDED — the body executes conditionally on a
#: test/iterator/with-item. When the descent passes through one, the guard must
#: match across all three sides or the inner statement's divergence is NOT a pure
#: value resolution (a one-sided merge would drop the differing guard logic).
_GUARDED_BODY_TYPES = (
    ast.If, ast.For, ast.While, ast.With, ast.AsyncFor, ast.AsyncWith,
)
# Python <3.11 compat: Try also has a guarded body (the try block).
try:
    _GUARDED_BODY_TYPES = (*_GUARDED_BODY_TYPES, ast.Try, ast.ExceptHandler)
except AttributeError:  # pragma: no cover
    pass


def _descent_guards(node: ast.stmt) -> list[ast.AST]:
    """The guard expressions (``If.test``, ``For.iter``, ``With.items``, ...)
    encountered descending to the deepest last statement, in descent order.

    Empty for an unguarded descent (the leaf is reached through function/module
    bodies only, or is the top node itself). Used to verify the surrounding
    conditional/loop context matches across the three sides — ``if flag: y=1``
    vs ``if not flag: y=3`` have the same assignment target but DIFFERENT
    guards, so a one-sided merge would drop a branch's condition logic.
    """
    guards: list[ast.AST] = []
    cur: ast.AST = node
    while True:
        if isinstance(cur, _GUARDED_BODY_TYPES):
            # Extract the guard: If.test / While.test / For.iter / With.items /
            # Try (RR39-68: the guard is the EXCEPTION SHAPE — handler
            # types + finally/orelse presence, never the body: baking
            # the differing inner value into the guard made
            # sb==sc==sr unreachable for any try-guarded statement).
            if isinstance(cur, (ast.If, ast.While)):
                guards.append(cur.test)  # type: ignore[attr-defined]
            elif isinstance(cur, (ast.For, ast.AsyncFor)):
                guards.append(cur.iter)  # type: ignore[attr-defined]
            elif isinstance(cur, (ast.With, ast.AsyncWith)):
                # RR37-29: a stable structural key, never a live
                # container — the tuple reached ast.unparse, which
                # refuses non-nodes (AttributeError), so EVERY
                # with-guarded conflict declined the classification the
                # comparison exists to admit. The key is the WITH-ITEMS
                # (the context managers): dumping the whole node baked
                # the differing body value into the guard itself.
                guards.append(", ".join(  # type: ignore[arg-type]
                    ast.dump(i) for i in cur.items))
            elif isinstance(cur, ast.Try):
                # RR39-68: the With-items law (RR37-29) at the Try —
                # dumping the whole node baked the differing BODY
                # value into the guard, so sb == sc == sr was never
                # True for any try-guarded statement and value
                # resolution declined the entire class. The key is the
                # exception shape: handler types + finally presence.
                guards.append(", ".join(  # type: ignore[arg-type]
                    ast.dump(h.type) for h in cur.handlers if h.type)
                    + f"|finally={bool(cur.finalbody)}|orelse={bool(cur.orelse)}")
            elif isinstance(cur, ast.ExceptHandler):
                # Reachability note (the review pass): the descent
                # below follows only .body elements, and an
                # ExceptHandler is never a body element — this arm is
                # defensive shape-parity, kept so a future descent
                # through .handlers inherits the right guard key.
                guards.append(ast.dump(cur.type) if cur.type else "bare")
        body = getattr(cur, "body", None)
        if isinstance(body, list) and body:
            cur = body[-1]
            continue
        break
    return guards


def _classify_python(base: str, cur: str, rep: str) -> ValueResolution | None:
    """Value-resolution classification via the Python ast.

    All three sides' last statement must be the same node type. ``Return`` → a
    return value resolution. ``Assign`` / ``AugAssign`` → an assignment value
    resolution only when the target (and, for augmented, the operator) is
    identical across all three. Any other shape, a target mismatch, or a parse
    failure → ``None`` (not a value resolution).

    Each of current/replayed must be exactly ONE top-level statement (RR-N-68,
    the Python twin of Family-A's single-statement law): the classification
    licenses a one-sided merge as complete, so a side carrying extra preceding
    statements must not classify on its tail alone. Base is exempt — it may be
    a whole function/module (carrying its signature) while the
    current/replayed sides are hunk interiors — so each side's last statement
    is resolved via :func:`_deepest_last_stmt` before the type comparison.
    """
    mb, mc, mr = (
        _safe_parse_fragment(base),
        _safe_parse_fragment(cur),
        _safe_parse_fragment(rep),
    )
    if mb is None or mc is None or mr is None:
        return None
    if not (mb.body and mc.body and mr.body):
        return None
    # RR-N-68: a value resolution licenses a ONE-SIDED merge as complete —
    # so each side must be exactly ONE top-level statement. The classifier
    # compared only each side's LAST statement, so a side carrying extra
    # preceding statements (side-effect calls, definitions) classified on
    # its tail alone and the verifiers' value-resolution carve-outs passed
    # the one-sided copy unconditionally — the other side's extra statements
    # dropped silently. The Python twin of Family-A's _is_single_statement
    # (Phase 5.2). Base is exempt: it may carry the enclosing signature
    # (the _deepest_last_stmt contract) — and both sides having already
    # dropped base content is shared intent, not something a one-sided
    # pick changes.
    if len(mc.body) != 1 or len(mr.body) != 1:
        return None
    # RR11-51: the SIDES descend only through single-statement chains
    # (an interior multi-statement body or an else/except arm is extra
    # content a one-sided pick drops — the deepest-last statement alone
    # must never license it). Base keeps the full deepest-last descent
    # (the enclosing-signature contract).
    cs = _single_stmt_leaf(mc.body[-1])
    rs = _single_stmt_leaf(mr.body[-1])
    if cs is None or rs is None:
        return None
    bs = _deepest_last_stmt(mb.body[-1])
    # All three must be the same statement type.
    if not (type(bs) is type(cs) is type(rs)):
        return None
    # If the descent passed through conditional/loop guards, the guards must
    # match across all three sides. ``if flag: y=1`` vs ``if not flag: y=3``
    # share the assignment target ``y`` but the conditions differ — a one-sided
    # merge would drop a branch's condition logic (silent wrong merge). Compare
    # the guard ASTs by their unparsed source (structural equality at the same
    # descent depth).
    gb, gc, gr = (
        _descent_guards(mb.body[-1]),
        _descent_guards(mc.body[-1]),
        _descent_guards(mr.body[-1]),
    )
    if not (len(gb) == len(gc) == len(gr)):
        return None
    for gb_i, gc_i, gr_i in zip(gb, gc, gr):
        try:
            def _key(g):  # RR37-29: the With arm's ast.dump STRING
                # key passes through; nodes unparse as before
                return g if isinstance(g, str) else ast.unparse(g)
            sb, sc, sr = (_key(gb_i), _key(gc_i), _key(gr_i))
        except Exception:  # noqa: BLE001 - unparse can fail on exotic nodes
            return None
        if not (sb == sc == sr):
            return None
    if isinstance(bs, ast.Return):
        # RR11-51: bare-vs-valued parity (Family-A's law at its Python
        # twin) — return vs return None is a semantic difference.
        if not ((bs.value is None) == (cs.value is None)
                == (rs.value is None)):
            return None
        return ValueResolution(kind="return", target="")
    if isinstance(bs, ast.Assign):
        # RR13-14: ALL targets compare — targets[0]-only licensed a
        # one-sided pick on a CHAINED assignment (replayed's
        # a = b = 3 vs current's a = 2 classified as a value bump for
        # 'a', and the assignment to b silently discarded).
        if not (len(bs.targets) == len(cs.targets)
                == len(rs.targets)):
            return None
        try:
            tbs = [ast.unparse(t) for t in bs.targets]
            tcs = [ast.unparse(t) for t in cs.targets]
            trs = [ast.unparse(t) for t in rs.targets]
        except Exception:  # noqa: BLE001 - unparse can fail on exotic nodes
            return None
        if tbs == tcs == trs:
            return ValueResolution(
                kind="assignment", target=" = ".join(tbs))
        return None
    if isinstance(bs, ast.AnnAssign):
        # RR24-10: typed assignments (PEP 526's AnnAssign — a
        # DIRECT stmt subclass, NOT an Assign subtype) fell through
        # every branch to None, so every typed-constant bump
        # (TIMEOUT: int = 30) was rejected as a value resolution
        # and driven to retry loops on trivial bumps. The target
        # AND the annotation must agree across sides (an annotation
        # change is a TYPE change, not a value change), and every
        # side must carry a VALUE — a bare annotation (x: int) has
        # no value to resolve.
        if not (bs.value is not None and cs.value is not None
                and rs.value is not None):
            return None
        try:
            tb = ast.unparse(bs.target)
            tc = ast.unparse(cs.target)
            tr = ast.unparse(rs.target)
            ab = ast.unparse(bs.annotation)
            ac = ast.unparse(cs.annotation)
            ar = ast.unparse(rs.annotation)
        except Exception:  # noqa: BLE001 - unparse on exotic nodes
            return None
        if tb == tc == tr and ab == ac == ar:
            return ValueResolution(kind="assignment", target=tb)
        return None
    if isinstance(bs, ast.AugAssign):
        try:
            tb = ast.unparse(bs.target)
            tc = ast.unparse(cs.target)
            tr = ast.unparse(rs.target)
        except Exception:  # noqa: BLE001
            return None
        if tb == tc == tr and type(bs.op) is type(cs.op) is type(rs.op):
            return ValueResolution(kind="augassign", target=tb)
        return None
    return None


# ---------------------------------------------------------------------------
# Family A (Rust / JS / TS / Go / ...): leading-keyword + target-equality regex
# ---------------------------------------------------------------------------

#: A Family-A ``return`` statement: leading keyword (after optional modifiers)
#: is ``return``. Matched on the first non-whitespace token run of each side.
_A_RETURN_RE = re.compile(r"^\s*(?:(?:pub|export|public|private|static|unsafe|inline)\s+)*return\b")

#: A Family-A assignment: an optional ``let``/``var``/``const``/``mut`` binding
#: OR a bare assignment, capturing the TARGET (a simple name or ``obj.field``).
#: ``let x = ...`` / ``x = ...`` / ``var x: Type = ...`` all capture ``x``.
_A_ASSIGN_RE = re.compile(
    r"^\s*(?:(?:pub|export|public|private|static|unsafe|inline)\s+)*"
    r"(?:(?:let|var|const)\s+(?:mut\s+)?)?"  # optional binding keyword
    # S29-377 (probed live: C value conflicts escalated — int t = 10;
    # never classified, so the both-sides token pressure flagged every
    # one-value splice): an optional TYPED-DECLARATION prefix
    # (int x = / unsigned long flags =). The trailing = and the
    # prefix-signature comparison disambiguate: `t = 1` still matches
    # target t (the type group backtracks to None), and `int t = 1`
    # vs `long t = 2` carry DIFFERENT signatures -> declined (a type
    # change is not a value resolution).
    r"(?:[A-Za-z_][\w]*(?:\s+[A-Za-z_][\w]*)*(?:\s*[*&]+)*\s+)?"  # [*&]: ptr/ref declarators
    # (int* p = / Foo& r = — the S29-377b review probed them
    # live: every one declined, the same defect one shape
    # over; K&R glued-to-target `char *s` still declines —
    # handling it means touching the target group itself)
    # RR21-48: C/C++ pointer targets — the arrow operator
    # (node->value) and a leading dereference (*ptr), the deferred
    # touch the comment above names ('handling it means touching the
    # target group itself'); without them every pointer-field
    # assignment declined and a clean one-value conflict escalated.
    r"(?P<target>\*?[A-Za-z_][\w]*(?:(?:\.|->)[A-Za-z_][\w]*)*)"  # name, obj.field, ptr->field, *ptr
    r"(?P<type_annot>\s*:\s*[^=]+)?"  # RR-N-52: named — post-target
    # RR19-33: an optional compound-assignment operator (the Python
    # family's pinned augassign twin — an accumulator update with the
    # SAME target and operator is the same value-resolution trade).
    # The operator rides the signature: `x += 1` vs `x -= 2` differ in
    # semantics and decline, mirroring the Python family's pinned rule.
    r"\s*(?:(?P<aug><<|>>|\+|-|\*|/|%|&|\||\^)?=)(?!=)"
)                                      # the signature comparison
# RR-N-69: the negative lookahead rejects the first `=` of a `==`/`===`
# comparison — `status == 200;` used to match with target ``status``,
# licensing a one-sided merge of divergent comparison values through the
# verifiers' value-resolution carve-outs (an equality test is not an
# assignment; the design law: `=` must be a genuine assignment operator).


def _classify_family_a(base: str, cur: str, rep: str) -> ValueResolution | None:
    """Value-resolution classification for brace-delimited languages (regex).

    Heuristic but precise enough for the common cases: a ``return`` value
    resolution (all sides lead with ``return``) or an assignment value
    resolution (all sides bind/assign the SAME target, RHS diverges). Different
    leading keywords or different targets → ``None``.

    Phase 5.2 tightening: rejects multi-statement sides (a side with ``;`` or a
    newline separating two statements would let the classifier match the first
    and license dropping the second), and bare-vs-valued return divergence (a
    bare ``return`` vs ``return 5`` is a control-flow change, not a value
    resolution — picking one side changes whether the function returns a value).
    """
    b, c, r = (base or "").strip(), (cur or "").strip(), (rep or "").strip()
    if not (b and c and r):
        return None
    # Phase 5.2 / RR39-69: reject multi-statement sides. The count is
    # the SEMICOLON count (a newline is FORMATTING — a wrapped single
    # statement is one statement) and the brackets must balance (a
    # fragment whose closers live elsewhere is a region, not a
    # statement). Strip trailing ``;`` first (a single statement's
    # terminator is fine). Conservative: a ``;`` inside a string would
    # false-decline, but the union/disjoint rules catch those anyway.
    def _is_single_statement(s: str) -> bool:
        # Strip a single trailing ``;`` (the common statement terminator).
        s = s.rstrip()
        if s.endswith(";"):
            s = s[:-1]
        # RR39-69: newlines alone are FORMATTING (a long statement
        # wrapped across lines: `let x =\n    compute(y);`) — the
        # statement count is the SEMICOLON count; a wrapped single
        # statement is one statement. The blueprint's second half:
        # brackets must be BALANCED — a fragment whose braces/parens
        # don't close is a multi-statement region with the closers
        # elsewhere, never one statement.
        return ";" not in s and brackets_balanced(s)
    if not all(_is_single_statement(s) for s in (b, c, r)):
        return None
    # Return value resolution: all three lead with `return`.
    if _A_RETURN_RE.match(b) and _A_RETURN_RE.match(c) and _A_RETURN_RE.match(r):
        # Phase 5.2: bare-vs-valued return is a control-flow change. All three
        # must be bare returns OR all three must return a value.
        def _is_bare_return(s: str) -> bool:
            m = _A_RETURN_RE.match(s)
            if m is None:
                return False
            # Everything after the ``return`` keyword (and optional modifiers).
            after = s[m.end():].strip().rstrip(";").strip()
            return after == ""
        bare_b, bare_c, bare_r = _is_bare_return(b), _is_bare_return(c), _is_bare_return(r)
        if bare_b == bare_c == bare_r:
            return ValueResolution(kind="return", target="")
        return None  # mixed bare/valued — control-flow change
    # Assignment value resolution: all three assign/bind the SAME target.
    mb_, mc_, mr_ = _A_ASSIGN_RE.match(b), _A_ASSIGN_RE.match(c), _A_ASSIGN_RE.match(r)
    if mb_ and mc_ and mr_:
        tb, tc, tr = mb_.group("target"), mc_.group("target"), mr_.group("target")
        if tb == tc == tr:
            # The full binding signature — everything up to and including
            # the target (``let mut x``, ``let x``, ``const N``,
            # ``self.x``, C-style ``int t``) PLUS the post-target type
            # annotation — must match across all three sides. ``let mut
            # x = 1`` vs ``let x = 2`` share the target but ``mut`` is
            # semantically significant (the borrow checker); RR-N-52:
            # the prefix-slice comparison claimed to catch type
            # annotations but only could for PREFIX types (C's ``int
            # t``) — Rust/TS annotations FOLLOW the target
            # (``let x: i32 = 1`` vs ``let x: f64 = 2.0`` both sliced
            # to ``let x``), licensing a TYPE change as a value
            # resolution. The annotation group now rides the pair.
            sig_b = (b[: mb_.end("target")].strip(),
                     (mb_.group("type_annot") or "").strip(),
                     mb_.group("aug"))
            sig_c = (c[: mc_.end("target")].strip(),
                     (mc_.group("type_annot") or "").strip(),
                     mc_.group("aug"))
            sig_r = (r[: mr_.end("target")].strip(),
                     (mr_.group("type_annot") or "").strip(),
                     mr_.group("aug"))
            if sig_b == sig_c == sig_r:
                return ValueResolution(kind="assignment", target=tb)
    return None


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

from capybase.langs import any_of as _lang_any_of

#: Languages routed to the ast-based Python classifier.
_PY_LANGS = _lang_any_of("python")

#: Languages routed to the regex-based Family-A classifier (brace-delimited).
_A_LANGS = _lang_any_of(
    "rust", "javascript", "typescript", "go", "java",
    "c", "cpp", "csharp", "kotlin", "swift", "scala", "dart", "php",
)


def classify_value_resolution(
    base: str, current: str, replayed: str, language: str | None
) -> ValueResolution | None:
    """Classify a 3-way conflict as a value resolution, or ``None``.

    Returns a :class:`ValueResolution` when both sides preserve the same
    statement shape and only a value/expression diverged (a one-sided merge is
    correct). Returns ``None`` for genuine distinct additions, different
    statement shapes, unknown languages, or parse failures (callers apply their
    existing heuristics). Dispatches on ``language``: Python → ast, Family-A →
    regex. Never raises.
    """
    lang = (language or "").strip().lower()
    try:
        if lang in _PY_LANGS:
            return _classify_python(base or "", current or "", replayed or "")
        if lang in _A_LANGS:
            return _classify_family_a(base or "", current or "", replayed or "")
    except Exception:  # noqa: BLE001 - robustness; never raise on classification
        return None
    return None
