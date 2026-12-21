"""The deterministic repair rungs (Tier-A): brace/include/pystring/dead-code/fixit/cc/dup-eradication/side-consistency/side-consensus/prefix-dedup repairs + the majority-side rescue (RF-811).

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).

THE RUNGS AND THE FLOW'S LAW. A mechanism derives candidates and the
flow validates them; a mechanism that vets its own candidate and acts
on the verdict has taken the flow's role. Four rungs carry an internal
verdict anyway. They are kept, as recorded exceptions, each with what
it costs:

- ``_try_gcc_fixit_repair`` recompiles its candidate alone and declines
  it unless the lone compile reports strictly fewer errors than the
  buffer it started from. The lone compile is a different judge from
  the project build: a candidate the build would accept can be dropped
  on its word. It stays because the guard was written against a
  recorded corruption — a fix-it candidate carrying MORE errors than
  the buffer it repaired became the accepted best attempt — and its
  removal changes what a run accepts; a recorded run should measure
  that first.
- ``_try_deterministic_pystring_repair`` compiles the input to declare
  nothing to fix, and each of its quote repairs to choose among them.
  The compile is the gate's own syntax check for Python, so nothing is
  dropped that the gate would pass; but the rung returns ONE candidate,
  and choosing it is validation. Returning every variant needs a ladder
  that re-gates a list.
- The duplicate eradication's Python rail re-runs the validator's own
  finder on its result: the gate's authority, one gate run earlier —
  redundant, never a wrong drop.
- ``_try_boundary_glue`` (diagnostic_text.py) returns the first of its
  variants that compiles: the selection shape again.

Removing them is the lawful end state, and it is two changes rather
than one: the fix-it guard goes on its own (its candidate then meets
the build), and the two selection rungs go together with a ladder that
re-gates every variant a rung derives.
"""

from __future__ import annotations

import functools
import re

from capybase.conflict_model import CandidateResolution, ConflictUnit
from capybase.consensus import _strip_trailing_comment
from capybase.replay_plan import symbol_pattern


def _failure_messages(failures) -> str:
    """RR61-03: ONE failure-message join (the _msg twins' unification
    — the numbered local re-import (_re157) and the two identical
    closures were the drift-prone spelling wave 12 dropped from
    decisions.py for the same reason)."""
    return "\n".join(
        getattr(f, "message", "") or str(f) for f in (failures or []))
from capybase.diagnostic_text import _FIXIT_RE, _count_gcc_errors, _fixit_char_bounds, _python_seam_delimiter_variants, _unescape_fixit_text
from capybase.edit_patterns import (
    _code_tokens, _is_statement_line, _same_statement_head,
)
from capybase.langs import canonical_language, is_c_family
from capybase.marker_sides import _resolved_buffer
from capybase.verification import _CC_HEADER_SUFFIXES, _braces_balanced
from dataclasses import dataclass

def _try_majority_side_rescue(
    accepted: list[tuple["ConflictUnit", "CandidateResolution"]],
    escalated: list["UnitOutcome"],
) -> list[tuple["ConflictUnit", "CandidateResolution"]] | None:
    """Rescue escalated units by taking the file's majority-resolved side.

    When most resolved units took the SAME side (current or replayed) and one
    or more units escalated, try the majority side for each escalated unit.
    This catches file-wide refactors where per-unit resolution fails on one
    region (e.g., the LLM can't avoid duplicate definitions) but the correct
    resolution is to take the same side the other units already chose.

    Conservative — only fires when:
    - ≥3 total units (otherwise "majority" is meaningless for 1-of-2).
    - ≥2/3 of RESOLVED units took the same side.
    - The escalated unit's majority-side text is non-empty.
    - Phase 2's whole-file validation is the authoritative check.

    Returns a list of (unit, candidate) for the rescued units, or None.
    """
    total = len(accepted) + len(escalated)
    if total < 3 or len(accepted) < 2:
        return None
    # Determine which side the accepted units took.
    cur_count = rep_count = 0
    for unit, cand in accepted:
        cur_text = (getattr(getattr(unit, "current", None), "text", "") or "").strip()
        rep_text = (getattr(getattr(unit, "replayed", None), "text", "") or "").strip()
        res_text = (getattr(cand, "resolved_text", "") or "").strip()
        # RF-960: a unit whose sides are IDENTICAL conveys no side
        # preference — the `rep_text` arm matched it first and minted
        # an artificial replayed vote (an identical unit + one true
        # replayed unit read as a 2/3 supermajority)
        if cur_text == rep_text:
            continue
        if res_text == rep_text:
            rep_count += 1
        elif res_text == cur_text:
            cur_count += 1
    # RR29-06: CEIL — the floor made 2-or-4 accepted units a 50% bar
    # (a side-takeover candidate fabricated on a plurality, not the
    # documented supermajority; the >=2 gate makes n=2 reachable at
    # once).
    threshold = max(1, (len(accepted) * 2 + 2) // 3)  # ≥2/3
    if rep_count >= threshold and rep_count > cur_count:
        majority_side = "replayed"
    elif cur_count >= threshold and cur_count > rep_count:
        majority_side = "current"
    else:
        return None  # no clear majority
    # Build rescue candidates for each escalated unit.
    rescued: list[tuple] = []
    for outcome in escalated:
        unit = outcome.unit
        side_obj = getattr(unit, majority_side, None)
        side_text = getattr(side_obj, "text", "") or ""
        if not side_text.strip():
            continue  # don't rescue with empty text (could be wrong deletion)
        rescued.append((unit, CandidateResolution(
            candidate_id=f"{unit.unit_id}:{majority_side}_majority_rescue",
            unit_id=unit.unit_id,
            model_name="majority_side_rescue",
            resolved_text=side_text,
            provenance=f"deterministic_source_{majority_side}_only",
            prompt_version=f"majority_rescue.{majority_side}",
        )))
    return rescued if rescued else None

def _try_deterministic_brace_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> tuple[list[tuple[ConflictUnit, CandidateResolution]] | None, str]:
    """Attempt a deterministic brace-balance fix before invoking the LLM.

    The recurring splice-junction brace imbalance is a single-edit fix away
    from correct: the model merges each hunk correctly in isolation, but the
    spliced result has a stray or missing brace where the hunks meet.
    Re-prompting the model doesn't help (it can't see the junction), so we fix
    it directly when ``_try_balance_braces`` can balance the spliced buffer in
    one clean edit.

    Returns ``(result, diag_reason)`` where ``result`` is a replacement
    ``accepted`` list (the fault unit becomes a whole-file unit carrying the
    repaired buffer as its resolved_text), or ``None`` to defer to the LLM
    path. ``diag_reason`` is a short diagnostic string explaining the outcome
    (``"repaired"``, ``"not_brace_failure"``, ``"fault_idx_out_of_range"``,
    ``"splice_exception"``, ``"no_imbalance"``, ``"balance_failed"``,
    ``"revalidation_failed"``)
    so the caller can journal it for future diagnosis.

    Conservative on two axes: (1) the brace repair acts only on brace-only
    lines / unclosed blocks (see ``_try_balance_braces``), and (2) the repaired
    buffer is re-validated for brace balance before use.

    The repair replaces the whole ``accepted`` list with a single whole-file
    unit rather than back-projecting the fix onto one unit's ``resolved_text``.
    Back-projection is fragile: the stray brace often lives in the *original*
    text adjacent to the fault unit's span (not inside it), so a unit-local edit
    can't reach it. A whole-file unit is the honest representation — the
    deterministic fix produced a complete, correct file — and ``_resolved_buffer``
    returns its resolved_text verbatim (no re-splicing).
    """
    from capybase.verification import _brace_imbalance_line, _try_balance_braces

    # Only engage on the brace-coherence failure shape.
    is_brace_failure = any(
        "brace" in (getattr(f, "message", "") or "").lower()
        or "splice coherence" in (getattr(f, "message", "") or "").lower()
        for f in failures
    )
    if not is_brace_failure:
        return None, "not_brace_failure"
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None, "fault_idx_out_of_range"
    unit, _old_cand = accepted[fault_idx]
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        return None, "splice_exception"
    # Language for comment-marker awareness (Python '#' vs Rust '//').
    # The range guard above already returned, so the index is in range.
    _lang = accepted[fault_idx][0].language
    if _brace_imbalance_line(spliced, _lang) is None:
        return None, "no_imbalance"  # not actually a brace imbalance; nothing to fix
    repaired = _try_balance_braces(spliced, _lang)
    if repaired is None:
        return None, "balance_failed"  # couldn't balance in one edit → defer to LLM
    if _brace_imbalance_line(repaired, _lang) is not None:
        return None, "revalidation_failed"  # safety re-check (shouldn't happen)
    # Build a synthetic whole-file unit carrying the repaired buffer. This is
    # the correct representation: the deterministic fix produced a complete file.
    # ``_resolved_buffer`` returns its resolved_text verbatim (no splicing), and
    # ``verify_file``'s ``_has_whole_file_span`` guard handles the None span.
    wf_unit = unit.model_copy(update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id) or unit.unit_id) + ":bracefix",
        unit_id=unit.unit_id,
        model_name=getattr(_old_cand, "model_name", "deterministic") or "deterministic",
        resolved_text=repaired,
        prompt_version="deterministic_brace_repair",
        provenance="deterministic_brace_repair",
        self_reported_confidence=0.0,
        explanation="deterministic brace-balance repair (splice junction)",
    )
    return [(wf_unit, wf_cand)], "repaired"

def _try_include_local_dedup(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    repo_root=None,
    base_text: str | None = None,
) -> tuple[list[tuple[ConflictUnit, CandidateResolution]] | None, str]:
    """S30-157 (the user's build order): the include-vs-local-definition
    adjudication rung — duckdb-0143's cross-file duplicate class.

    The shape: the merge ADDS a header include while KEEPING local
    definitions of the same classes — the compile then dies on
    redefinition, and the in-file dedup (S28-206) sees no in-file
    duplicate because the collision is CROSS-FILE. The adjudication:
    the LOCAL definitions are the resolution's own content (the tree's
    truth for this buffer); the ADDED include is the interloper — remove
    it. The exception: when the buffer's occurrence is a bare FORWARD
    DECLARATION (``class X;``) while the header fully declares X, the
    include is the richer form and STAYS (the rung declines).

    Fires only on redefinition-class failures naming a collision the
    include target actually declares (each removal is evidenced). The
    header scan needs the worktree root; without it the rung declines
    (never guesses). Returns (repaired, "include_local") or
    (None, reason).
    """
    msgs = _failure_messages(failures)
    if not re.search(r"redefinition|redefine|duplicate", msgs, re.I):
        return None, "not_redefinition"
    if not accepted:
        return None, "no_units"
    if repo_root is None:
        return None, "no_repo_root"
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 — splice may fail on bad spans
        return None, "splice_failed"
    from pathlib import Path as _P157

    # RR-N-15: member-split sub-units carry a base SLICE that lacks the
    # file header's include block — every file-header include then read
    # as ADDED and a pre-existing include could be removed. The caller
    # supplies the stage-1 WHOLE-FILE base; fail open to the unit's own
    # text when it doesn't have one.
    if base_text is None:
        base_text = (getattr(
            getattr(accepted[0][0], "base", None), "text", "") or "")
    base_inc = {ln.strip() for ln in base_text.split("\n")
                if ln.strip().startswith("#include")}
    buf_lines = spliced.split("\n")
    # the names each side of the collision: full definitions in the
    # buffer (a body follows) vs bare forward decls
    # a FULL definition opens a body (`class X {` / `struct X final {`);
    # a bare FORWARD DECLARATION is exactly `class X;` (a trailing //
    # comment is tolerated — `class Foo;  // fwd` is a decl, not a def)
    _rx_def = re.compile(
        r"^\s*(?:class|struct)\s+(?:final\s+)?([A-Za-z_]\w*)"
        r"\s*(?:final\s*)?\{")
    _rx_fwd = re.compile(
        r"^\s*(?:class|struct)\s+([A-Za-z_]\w*)\s*;\s*(?://.*)?$")
    full_defs: set[str] = set()
    fwd_decls: set[str] = set()
    for ln in buf_lines:
        m = _rx_def.match(ln)
        if m:
            full_defs.add(m.group(1))
            continue
        f = _rx_fwd.match(ln)
        if f:
            fwd_decls.add(f.group(1))
    if not full_defs:
        return None, "no_local_definitions"
    removed: list[int] = []
    evidence: list[str] = []
    for i, ln in enumerate(buf_lines):
        t = ln.strip()
        if not t.startswith("#include") or t in base_inc:
            continue
        m = re.match(r'#include\s+[<"]([^">]+)[">]', t)
        # the validator's header vocabulary, not this rung's own hand
        # tuple: the copies disagreed on .H/.inl/.tcc and the rung
        # skipped includes the vocabulary adjudicates (compared on the
        # LOWERED suffix, as verification compares conflict paths)
        if not m or _P157(m.group(1)).suffix.lower() \
                not in _CC_HEADER_SUFFIXES:
            continue
        hdr = _P157(repo_root) / m.group(1)
        try:
            hdr_text = hdr.read_text(encoding="utf-8",
                                     errors="replace")
        except OSError:
            continue  # not in this tree — not ours to adjudicate
        # the definition regex per header line: a name the header DEFINES
        # (a body follows) counts. A bare forward declaration in the
        # header does not — it only names what the buffer goes on to
        # define, so the two do not collide and the include stays. The
        # conservative reading: a header is dropped only for a name it
        # defines itself.
        hdr_names = set()
        for ln2 in hdr_text.split("\n"):
            mm = _rx_def.match(ln2)
            if mm:
                hdr_names.add(mm.group(1))
        collisions = sorted((hdr_names & full_defs) - fwd_decls)
        if collisions:
            removed.append(i)
            evidence.append(
                f"{m.group(1)} declares {', '.join(collisions[:4])} "
                f"(also defined locally) — include dropped")
    if not removed:
        return None, "no_collision"
    out = [ln for j, ln in enumerate(buf_lines) if j not in set(removed)]
    repaired = "\n".join(out)
    unit, _old = accepted[0]
    wf_unit = unit.model_copy(update={"marker_span": None,
                                      "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(unit.unit_id + ":inclocal"),
        unit_id=unit.unit_id,
        model_name="deterministic",
        resolved_text=repaired,
        prompt_version="deterministic_include_local_dedup",
        provenance="deterministic_include_local_dedup",
        self_reported_confidence=0.0,
        explanation=(
            "S30-157 include-vs-local adjudication: removed the ADDED "
            "include(s) whose target re-declares classes the buffer "
            "defines locally — " + "; ".join(evidence[:3])),
    )
    return [(wf_unit, wf_cand)], "include_local"

def _strip_string_literals(line: str) -> str:
    """One source line with "…"/'…' literals (escape-aware) and // comments
    removed — for S30-247's bracket-balance check, so bracket characters
    inside string content (fmt format strings like ``"{:{o}"``) don't
    skew the count. Deliberately simple: no raw strings, no block
    comments — miscounts there fall conservative (a legitimate block
    declines dedup; a false removal is never allowed through).
    """
    out: list[str] = []
    i = 0
    n = len(line)
    quote: str | None = None
    while i < n:
        ch = line[i]
        if quote:
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'":
            quote = ch
            i += 1
            continue
        if ch == "/" and i + 1 < n and line[i + 1] == "/":
            break  # line comment — the rest of the line is not code
        out.append(ch)
        i += 1
    return "".join(out)

def _try_identical_block_dedup(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
) -> tuple[list[tuple[ConflictUnit, CandidateResolution]] | None, str]:
    """S28-206: remove one copy of a byte-identical duplicated block.

    The fmt-0003 class (a cross-era fixed point): the splice ECHOED a
    whole block — TEST(ChronoTest, InvalidWidthId) appears at lines 299
    and 304, character-identical — and gtest's macro expansion reports
    "redefinition of class ..._Test" (sim 1.00 content minus one
    duplicate). Fires only when the failures name redefinition/duplicate
    AND a non-adjacent byte-identical block (>= 3 lines, non-blank)
    exists; the LATER copy is removed. Returns (repaired, "deduped") or
    (None, reason). Deterministic, zero model requests; validated by the
    caller's whole-file gate."""
    # S31T4-IMPROVE α2a (libuv-0056's find): clang says "defined more
    # than once" where gcc says "redefinition" — the old trigger
    # missed the clang wording entirely, so the rung declined on
    # failures it was built to repair.
    msgs = _failure_messages(failures)
    if not re.search(
            r"redefinition|redefine|duplicate|"
            r"defined more than once|already defined|"
            r"defined multiple times", msgs, re.I):
        return None, "not_redefinition"
    # S28-206 redesign (the pilot's FAIL): the duplicated block must
    # carry the redefinition's NAMED symbol — parse "redefinition of
    # 'X'" and require a meaningful token of X (>= 4 chars, split on
    # underscores) to appear in the block. The pilot's false positive
    # was a GENERIC 3-line helper tail (`return time; }` repeated
    # across make_hour/make_minute) that carries no symbol — this rule
    # filters it and every boilerplate shape like it.
    # S30-247 (fmt-0003's lesson): the filter must never DISARM. When the
    # failure text names no 'redefinition of X' symbol, the old code set
    # tokens=[] and the boilerplate filter silently turned OFF — any
    # byte-identical 3-line block qualified, and the dedup removed a
    # LEGITIMATE boilerplate closer (`fmt::format_error);` + `}` + blank,
    # byte-identical across two DIFFERENT gtest cases), converting a
    # benign echo into an unterminated macro. No parseable name ⇒ no
    # scan: the dedup is a narrow repair for a named-redefinition
    # failure, and it declines rather than guessing which duplicate
    # is the echo.
    named = re.search(r"redefinition of ['\u2018]([^'\u2019]+)['\u2019]", msgs)
    if not named:
        # α2a: the clang/gcc sibling wordings — the quoted name BEFORE
        # the phrase ("function 'X' defined more than once", "'X' has
        # already been defined", "'X' redefined").
        named = re.search(
            r"[`'\u2018]([A-Za-z_][\w:.]*)[`'\u2019][^.\n]{0,40}"
            r"(?:defined more than once|already been defined|redefined"
            r"|defined multiple times)",
            msgs)
    if not named:
        return None, "no_named_symbol"
    tokens = [t for t in named.group(1).replace("::", "_").split("_")
              if len(t) >= 4]
    # RR43-38 (RF-895): a symbol whose every underscore-token is SHORTER
    # than 4 chars ('tm', 'Foo', 'uv_fs', 'std::tm') yields an EMPTY
    # token list — and `if tokens and not any(...)` silently turned the
    # boilerplate filter OFF, so ANY byte-identical balanced 3-line
    # block was deleted from wherever it sat (an unrelated function's
    # `if (!p) return -1;` guard), accepted or declined purely on
    # symbol-name LENGTH. S30-247's law extended from no-name to
    # too-short-name: the token filter never disarms the rung — an
    # empty list declines it ("no_named_symbol" semantics: the dedup
    # cannot tie a duplicate block to the named symbol, so it refuses
    # to guess which copy is the echo).
    if not tokens:
        return None, "no_named_symbol"
    # RF-958: the empty-accepted guard rides FIRST (the sibling rungs'
    # own order — the splice ran before the decline, exercising
    # exception handling for a shape that can never repair)
    if not accepted:
        return None, "no_units"
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 — splice may fail on bad spans
        return None, "splice_failed"
    lines = spliced.split("\n")
    n = len(lines)
    min_block = 3
    # hash every block start for length min_block..12
    for size in range(min_block, 13):
        seen: dict[tuple, int] = {}
        for i in range(0, n - size + 1):
            block = tuple(lines[i:i + size])
            if not any(ln.strip() for ln in block):
                continue  # blank runs are legitimately repeated
            blob = "\n".join(block)
            if not any(t in blob for t in tokens):
                continue  # not the redefinition's block — boilerplate
            key = tuple(ln.rstrip() for ln in block)
            if key in seen:
                j = seen[key]
                if i - j >= size:  # non-adjacent (no overlap)
                    # S30-247: the removed block must be bracket-BALANCED
                    # (net `(){}[]` delta zero over code, literals
                    # stripped). A whole echoed block (function/test/
                    # class) is self-contained; the fmt-0003 false
                    # positive was an UNBALANCED fragment closer (`);` +
                    # `}` net -2) whose removal unterminated the next
                    # macro. Removing a balanced block cannot change the
                    # file's balance; removing an unbalanced one always
                    # does. Literal-stripped counting — the raw form
                    # false-declines real echoes (fmt format strings like
                    # "{:{o}" carry unbalanced braces INSIDE strings);
                    # strip "…"/'…' (escape-aware) and // comments first.
                    delta = 0
                    for bline in block:
                        stripped = _strip_string_literals(bline)
                        for ch in stripped:
                            if ch in "([{":
                                delta += 1
                            elif ch in ")]}":
                                delta -= 1
                    if delta != 0:
                        continue
                    unit, _old = accepted[0]
                    repaired_lines = (
                        lines[:i] + lines[i + size:])
                    repaired = "\n".join(repaired_lines)
                    wf_unit = unit.model_copy(
                        update={"marker_span": None,
                                "unit_kind": "whole_file"})
                    wf_cand = CandidateResolution(
                        candidate_id=(unit.unit_id + ":blockdedup"),
                        unit_id=unit.unit_id,
                        model_name="deterministic",
                        resolved_text=repaired,
                        prompt_version="deterministic_block_dedup",
                        provenance="deterministic_block_dedup",
                        self_reported_confidence=0.0,
                        explanation=(
                            f"S28-206 identical-block dedup: removed the "
                            f"later copy of a {size}-line byte-identical "
                            f"block at lines {j + 1}-{j + size} / "
                            f"{i + 1}-{i + size}"),
                    )
                    return [(wf_unit, wf_cand)], "deduped"
            else:
                seen[key] = i
    return None, "no_duplicate_block"

def _try_deterministic_pystring_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> tuple[list[tuple[ConflictUnit, CandidateResolution]] | None, str]:
    """Deterministically terminate an unterminated python triple-quoted
    string before invoking the LLM (S28-79's python repair-ladder lever).

    The census's dominant python signature (~60 validation hits) is
    ``unterminated (triple-quoted) string literal``: the model merges
    docstring blocks and drops a closer, the string swallows the rest of
    the file, and every CEGIS retry reproduces the same imbalance. Like
    the brace repair, the model can't see the whole-file state, so the
    fix is direct: close the string at the SyntaxError's detected line
    (or EOF) and let the pipeline's validators judge the result.

    Same contract as ``_try_deterministic_brace_repair``: returns
    ``(replacement_accepted, "repaired")`` or ``(None, diag_reason)`` —
    with this rung's OWN vocabulary, not the brace rung's:
    ``"not_string_failure"``, ``"fault_idx_out_of_range"``,
    ``"not_python"``, ``"splice_exception"``, ``"seam_shaped"``,
    ``"no_imbalance"``, ``"balance_failed"``, ``"revalidation_failed"``.
    """
    from capybase.verification import (
        _py_string_imbalance, _try_close_unterminated_string,
    )

    is_pystring_failure = any(
        "unterminated" in (getattr(f, "message", "") or "")
        and "string literal" in (getattr(f, "message", "") or "")
        for f in failures
    )
    if not is_pystring_failure:
        return None, "not_string_failure"
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None, "fault_idx_out_of_range"
    unit, _old_cand = accepted[fault_idx]
    if (unit.language or "").strip().lower() != "python":
        return None, "not_python"
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        return None, "splice_exception"
    # S30-21b: THE SEAM GUARD — an ORPHANED delimiter (the conflict
    # boundary cut the docstring OPENER; the closer survives
    # downstream) also reads as "unterminated string", but this rung's
    # closer-append SWALLOWS the file tail — the destructive variant
    # the S30-21b live-failure wiring exposed. When a standalone-
    # delimiter insertion parses, the defect is seam-shaped: decline,
    # and the seam-delimiter rung (later in the fall-through) inserts
    # the MATCHED delimiter instead.
    import ast as _ast_sg
    try:
        _ast_sg.parse(spliced)
    except SyntaxError as _sg_exc:
        if _python_seam_delimiter_variants(
                spliced, getattr(_sg_exc, "lineno", None) or 1):
            return None, "seam_shaped"
    detected = None
    for f in failures:
        m = re.search(r"detected at line (\d+)",
                       getattr(f, "message", "") or "")
        if m:
            detected = int(m.group(1))
            break
    # S28-259.1: the SCANNER is not the authority — the pilot's 0052
    # reconstruction fails py_compile while the scanner sees no
    # imbalance (the cross-unit docstring-glue class). When the
    # failures carry a detected line, the compile-judged form runs even
    # when the scanner is silent; py_compile decides.
    imb = _py_string_imbalance(spliced)
    if imb is None and detected is None:
        return None, "no_imbalance"
    if imb is None:
        # S28-259.1: scanner-silent + a detected line — the compile is
        # the arbiter of the DEFECT too: a buffer that already compiles
        # has nothing to fix (a stale failure message must not trigger
        # a stray-opener insert).
        from capybase.verification import _py_compile_clean
        if _py_compile_clean(spliced):
            return None, "no_imbalance"
    repaired = None
    if imb is not None:
        repaired = _try_close_unterminated_string(spliced, detected_line=detected)
    if repaired is None and detected is not None:
        # S28-80's python-authority rule (parity with the splice-level
        # form): the scanner's line-parity can disagree with python's real
        # tokenizer about where the string opens. When a detected line is
        # present, close there and let py_compile judge the candidate.
        from capybase.verification import _py_compile_clean
        _lines = spliced.split("\n")
        if 1 <= detected <= len(_lines):
            _lines.insert(detected - 1, '"""')
            _candidate = "\n".join(_lines)
            if _candidate != spliced and _py_compile_clean(_candidate):
                repaired = _candidate
    if repaired is None:
        return None, "balance_failed"
    # S28-259.1: the revalidation authority follows the gate's — when
    # the scanner was silent on the input, a compiling candidate is
    # accepted even if the scanner still reads an imbalance (py_compile
    # is the judge; the beam's own gate re-validates downstream).
    if imb is not None and _py_string_imbalance(repaired) is not None:
        return None, "revalidation_failed"
    if imb is None:
        if not _py_compile_clean(repaired):
            return None, "revalidation_failed"
    wf_unit = unit.model_copy(update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id) or unit.unit_id) + ":pystringfix",
        unit_id=unit.unit_id,
        model_name=getattr(_old_cand, "model_name", "deterministic") or "deterministic",
        resolved_text=repaired,
        prompt_version="deterministic_pystring_repair",
        provenance="deterministic_pystring_repair",
        self_reported_confidence=0.0,
        explanation="deterministic triple-quote termination repair",
    )
    return [(wf_unit, wf_cand)], "repaired"

def _unit_grain_failures(failures: list, composed_range
                         ) -> list:
    """R32-OBS-1: translate the composed-file flagged lines into the
    fault unit's grain — the unit-text leg classifies resolved_text
    (unit lines) while detail["line"] is composed-file grain; a
    mid-file unit never coincides, so RR32-05's flagged-occurrence
    law saw no intersection and every within-unit repair silently
    rode the composed leg. Range is 0-based inclusive (S30-173);
    failures outside it are dropped (not this unit's text)."""
    _start, _end = composed_range
    out = []
    for f in failures:
        _ln = (getattr(f, "detail", None) or {}).get("line")
        if (isinstance(_ln, int)
                and _start + 1 <= _ln <= _end + 1):
            _d = dict(getattr(f, "detail", None) or {})
            _d["line"] = _ln - _start     # composed line -> unit line
            out.append(f.model_copy(update={"detail": _d}))
    return out

def _try_deterministic_dead_code_repair(
    failures: list,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
    original: str | None = None,
    composed_range=None,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """Attempt a deterministic dead-statement deletion before the LLM.

    A stacked-return merge hard-fails the whole-file ``unreachable_code``
    validator: the model emitted both sides' return statements back to
    back, and the second is dead. The repair deletes the flagged
    statements (whole spans, multi-line included) from the fault
    candidate's resolved text — zero model calls — and the beam
    re-validates the file before landing. Returns the replacement
    ``accepted`` list, or ``None`` to defer to the LLM path.

    RR15-37 follow-up — THE COMPOSED-BUFFER LEG: the detector validates
    the SPLICED FILE, but dead code can sit in the shared context beyond
    the unit's own text (the model's resolution ends with its own
    return; the original body's return survives the splice one line
    below — unreachable INSIDE the method, invisible to a unit-text
    repair and unparseable as a bare fragment). When the unit-text leg
    declines, repair the COMPOSED buffer and return a whole-file unit
    (the preprocessor rung's contract). Without this leg the phase-2
    rungs all declined and the side fallback silently swapped the file
    to one side — erasing replayed obligations without ever meeting the
    causal obligation guard (p39b: the whole point of that guard).
    """
    from capybase.verification import whole_file_dead_code_repair

    # RF-954: the negative guard — a direct caller passing the
    # unattributed sentinel (-1) made accepted[-1] silently target
    # the LAST unit instead of declining (the sibling
    # _try_decl_signature_repair's own law, two rungs up)
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    unit, cand = accepted[fault_idx]
    # R32-OBS-1: the unit-text leg classifies unit grain — translate
    # the composed-file flagged lines into it when the caller knows
    # the fault unit's composed range (S30-173 coordinates); without
    # a range the failures pass through (grains coincide or decline).
    _unit_failures = (
        _unit_grain_failures(failures, composed_range)
        if composed_range is not None else failures)
    repaired = whole_file_dead_code_repair(
        cand.resolved_text or "", _unit_failures)
    if repaired is not None:
        text, _deleted = repaired
        new_cand = cand.model_copy(update={
            "resolved_text": text,
            "candidate_id": cand.candidate_id + ":dead-code-repair",
            "provenance": "deterministic_dead_code_repair",
            "self_reported_confidence": 0.8,
            "explanation": (
                "S28-133: unreachable statements after the unconditional "
                "terminator deleted"),
        })
        new_accepted = list(accepted)
        new_accepted[fault_idx] = (unit, new_cand)
        return new_accepted
    # the composed-buffer leg: dead code beyond the unit's own text
    if original is None:
        return None
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 — splice may fail on bad spans
        return None
    composed = whole_file_dead_code_repair(spliced, failures)
    if composed is None:
        return None
    wf_unit = unit.model_copy(update={
        "marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(cand, "candidate_id", unit.unit_id)
                      or unit.unit_id) + ":dead-code-repair",
        unit_id=unit.unit_id,
        model_name=getattr(cand, "model_name", "deterministic")
        or "deterministic",
        resolved_text=composed[0],
        prompt_version="deterministic_dead_code_repair",
        provenance="deterministic_dead_code_repair",
        self_reported_confidence=0.0,
        explanation=("S28-133/RR15-37: unreachable statements deleted "
                     "from the composed buffer (cross-unit splice)"),
    )
    return [(wf_unit, wf_cand)]

def _try_deterministic_preprocessor_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """Attempt a deterministic ``#if/#endif`` balance fix before the LLM.

    The entity-splitting + splice pipeline can leave a whole-file preprocessor
    imbalance that no single sub-unit owns — e.g. a conflict region sliced mid-
    file that opens an ``#if`` without its ``#endif`` (the match is upstream of
    the marker block). Re-prompting the model may not help (it sees one unit at
    a time and can't reach the upstream directive), so we fix it directly when
    ``_try_balance_preprocessor`` can balance the spliced buffer in one clean
    edit (remove a stray bare ``#endif``, or append a missing ``#endif``).

    Mirrors :func:`_try_deterministic_brace_repair`. Returns a replacement
    ``accepted`` list (the fault unit becomes a whole-file unit carrying the
    repaired buffer as its resolved_text), or ``None`` to defer to the LLM path.
    Conservative: acts only on C/C++ and when one edit fully balances, and the
    repaired buffer is re-validated for preprocessor balance before use.
    """
    from capybase.verification import (
        _preprocessor_imbalance_line, _try_balance_preprocessor,
    )

    # Only engage on a preprocessor-coherence failure shape.
    is_pp_failure = any(
        "preprocessor" in (getattr(f, "message", "") or "").lower()
        for f in failures
    )
    if not is_pp_failure:
        return None
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    # The range guard above already returned, so the index is in range.
    _lang = accepted[fault_idx][0].language
    if not is_c_family(_lang):
        return None
    unit, _old_cand = accepted[fault_idx]
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        return None
    if _preprocessor_imbalance_line(spliced) is None:
        return None  # not actually a preprocessor imbalance
    repaired = _try_balance_preprocessor(spliced)
    if repaired is None:
        return None  # couldn't balance in one edit → defer to LLM
    if _preprocessor_imbalance_line(repaired) is not None:
        return None  # safety re-check (shouldn't happen, but never trust)
    wf_unit = unit.model_copy(update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id) or unit.unit_id) + ":ppfix",
        unit_id=unit.unit_id,
        model_name=getattr(_old_cand, "model_name", "deterministic") or "deterministic",
        resolved_text=repaired,
        prompt_version="deterministic_preprocessor_repair",
        provenance="deterministic_preprocessor_repair",
        self_reported_confidence=0.0,
        explanation="deterministic #if/#endif balance repair (cross-unit splice)",
    )
    return [(wf_unit, wf_cand)]

def _try_gcc_fixit_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
    journal=None,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """Apply gcc's own structured fix-it hints to the whole-file buffer.

    When gcc compiles with ``-fdiagnostics-parseable-fixits``, it emits
    ``fix-it:`` lines containing exact insert/replace/delete ranges. This
    subsumes the hand-coded regex patterns in ``_try_deterministic_cc_repair``
    — gcc covers more error types (missing tokens, wrong punctuation, type
    mismatches that affect parse, etc.) with surgical precision.

    Runs BEFORE the regex-based cc repair as a higher-fidelity first attempt.
    Safety: the full validation pipeline (both-sides-represented, intent
    coverage, Phase B re-verify) still runs on the repaired buffer.
    """
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    unit, _old_cand = accepted[fault_idx]
    lang = unit.language or ""
    if not is_c_family(lang):
        return None

    # Only run when there's a compile failure with a parse error. Check the
    # failure messages for a gcc error line — if there's no error, there's
    # nothing to fix.
    has_cc_error = any(
        "error:" in (getattr(f, "message", "") or "").lower()
        for f in failures
    )
    if not has_cc_error:
        return None

    # Resolve the gcc binary path (same resolver as CcsSyntaxValidator).
    # RR40-10: the same C++-ness question every compile seat asks — a
    # C++ .h header classified "c" by extension compiles as C++. Sniffed
    # on the conflicted original plus the accepted resolutions (the unit
    # gate's rule — both sides AND the candidate) without splicing, so
    # the no-compiler early return still precedes the splice.
    from capybase.adapters.lsp import _resolve as _resolve_cc
    from capybase.verification import _speaks_cpp
    _cpp_lang = _speaks_cpp(lang, unit.path or "", "\n".join(
        [original or ""] + [getattr(c, "resolved_text", "") or ""
                            for _u, c in accepted]))
    cc = _resolve_cc("g++" if _cpp_lang else "gcc")
    if cc is None:
        return None  # no compiler → can't get fix-its

    # RR57-60: the house "splice may fail on bad spans" guard — the
    # ten sibling sites wear it; this bare call let a ValueError from
    # splice_all_resolutions kill the final deterministic beam
    # mid-ladder (the four rungs after fixit never ran for the round).
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 — splice may fail on bad spans
        return None
    if not spliced:
        return None

    std = "c++17" if _cpp_lang else "c11"
    suffix = ".cpp" if _cpp_lang else ".c"
    import os as _os_fixit
    import subprocess as _sp_fixit
    import tempfile
    from pathlib import Path as _P
    from capybase.process_hygiene import scratch_dir

    def _write_cc_source(text: str) -> str:
        with tempfile.NamedTemporaryFile(
            mode="w", suffix=suffix, delete=False, encoding="utf-8",
            errors="surrogateescape", dir=scratch_dir(),
        ) as tf:
            tf.write(text)
            return tf.name

    _cc_env = {**_os_fixit.environ, "LC_ALL": "C"}
    tmp_path = _write_cc_source(spliced)
    try:
        proc = _sp_fixit.run(
            [cc, "-fsyntax-only", f"-std={std}",
             "-fdiagnostics-parseable-fixits", tmp_path],
            capture_output=True, text=True, stdin=_sp_fixit.DEVNULL,
            env=_cc_env, errors="replace", timeout=30,
        )
    except Exception:  # noqa: BLE001 — fix-it is advisory
        return None
    finally:
        _P(tmp_path).unlink(missing_ok=True)

    stderr = proc.stderr or ""

    if proc.returncode == 0:
        return None  # already compiles — no fix needed

    # Parse fix-it lines from stderr.
    fixits = []
    for m in _FIXIT_RE.finditer(stderr):
        sl, sc, el, ec, text = (
            int(m.group(1)), int(m.group(2)),
            int(m.group(3)), int(m.group(4)),
            _unescape_fixit_text(m.group(5)),
        )
        fixits.append((sl, sc, el, ec, text))

    if not fixits:
        return None  # gcc didn't suggest any fix-its

    # Apply fix-its in REVERSE order (bottom-up) so line numbers don't shift.
    lines = spliced.split("\n")
    for sl, sc, el, ec, text in sorted(fixits, key=lambda f: (-f[0], -f[1])):
        if sl < 1 or sl > len(lines):
            continue
        line_idx = sl - 1
        line = lines[line_idx]
        # If the fix-it spans multiple lines, only apply single-line fixes
        # (multi-line fix-its are rare and complex to apply safely).
        if sl != el:
            continue
        # the hint's columns are bytes; the slice below is characters
        col_start, col_end = _fixit_char_bounds(line, sc, ec)
        # S28-279: an unescaped fix-it may still carry REAL newlines (a
        # multi-line insertion, e.g. gcc's missing-include hints). Splice
        # the first line in place and insert the remainder as new lines;
        # reverse-order application keeps earlier line numbers valid.
        if "\n" in text:
            parts = text.split("\n")
            lines[line_idx] = line[:col_start] + parts[0] + line[col_end:]
            for k, extra in enumerate(parts[1:], start=1):
                lines.insert(line_idx + k, extra)
            continue
        # Apply: replace [col_start:col_end] with text, or insert at col_start.
        new_line = line[:col_start] + text + line[col_end:]
        lines[line_idx] = new_line

    repaired = "\n".join(lines)
    if repaired == spliced:
        return None  # no change — fix-its were no-ops

    # Brace-balance safety check (same as _try_deterministic_cc_repair).
    if not _braces_balanced(repaired, lang):
        return None

    # S28-279(b), ERROR MONOTONICITY: a fix-it candidate is accepted only
    # when its own gcc pass reports STRICTLY FEWER errors than the buffer
    # we started from (zero counts as strictly fewer). php-0116's r1
    # carried MORE errors than its byte-perfect r0 — the arm had applied
    # parse-recovery guesses to an error class the standalone header gate
    # cannot judge (S28-280) — and the corrupted buffer still became the
    # accepted best attempt.
    _orig_errs = _count_gcc_errors(stderr)
    _mono_path = _write_cc_source(repaired)
    try:
        _mono = _sp_fixit.run(
            [cc, "-fsyntax-only", f"-std={std}", _mono_path],
            capture_output=True, text=True, stdin=_sp_fixit.DEVNULL,
            env=_cc_env, errors="replace", timeout=30,
        )
    except Exception:  # noqa: BLE001 — the guard is advisory
        return None
    finally:
        _P(_mono_path).unlink(missing_ok=True)
    _new_errs = _count_gcc_errors(_mono.stderr or "")
    if _new_errs >= _orig_errs and _new_errs > 0:
        if journal is not None:
            journal("fixit_declined_reason", {
                "reason": "no_error_improvement",
                "errors_before": _orig_errs,
                "errors_after": _new_errs,
            })
        return None

    wf_unit = unit.model_copy(update={
        "marker_span": None, "unit_kind": "whole_file",
    })
    wf_cand = CandidateResolution(
        candidate_id=(_old_cand.candidate_id if _old_cand else "cc") + ":gccfixit",
        unit_id=unit.unit_id,
        model_name="gcc-fixit",
        prompt_version="gcc_fixit.v1",
        resolved_text=repaired,
        provenance="deterministic_gcc_fixit",
        self_reported_confidence=0.0,
    )
    return [(wf_unit, wf_cand)]

def _try_deterministic_cc_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """Compiler-diagnostic-driven deterministic repair for C/C++ candidates.

    Reads the gcc/clang error message from the failures, classifies it via
    ``_classify_ccs_parse_error``, and generates minimal repair hypotheses at
    the compiler-identified line. Each hypothesis is a single-token insertion
    or deletion — no semantic changes. Validates via ``_braces_balanced``
    before returning.

    Targets the 36 WHOLE_FILE_FAILED C cases at avg sim 0.978 where the model's
    output is semantically correct but has a small structural defect (missing
    ``;``, missing ``}``, stray char). The existing brace repair re-derives
    the imbalance structurally; this consumes gcc's diagnostic directly, which
    pinpoints the exact line.

    Returns a replacement ``accepted`` list (same whole-file-unit pattern as
    ``_try_deterministic_brace_repair``), or ``None`` to defer to the LLM.
    """
    from capybase.verification import (
        _classify_ccs_parse_error, _parse_cc_error_line,
    )

    # Gate: a classifiable parse error first, then the language law —
    # R69-IC1: C/C++ keeps every category; rust admits ONLY
    # missing_semicolon (the one-token class whose repair is
    # language-portable — the brace/paren classes run through C-shaped
    # validators and stay C-only).
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    unit, _old_cand = accepted[fault_idx]
    _lang = unit.language
    # Find the first classifiable failure message.
    category = None
    error_line = None
    for f in failures:
        msg = getattr(f, "message", "") or ""
        cat = _classify_ccs_parse_error(msg)
        if cat is not None:
            category = cat
            error_line = _parse_cc_error_line(msg)
            break
    if category is None:
        return None  # no classifiable parse error → defer to existing repairs/LLM
    if not is_c_family(_lang) and not (
            _lang in ("rust",) and category == "missing_semicolon"):
        return None

    # Build the whole-file buffer to repair.
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        return None

    lines = spliced.split("\n")
    # Convert 1-based gcc line to 0-based index.
    target_idx = (error_line - 1) if error_line and error_line > 0 else None

    repaired = None

    if category == "missing_semicolon" and target_idx is not None:
        # Insert ';' at end of the line before the error line (gcc points AT
        # the token after the missing ';', so the missing ';' goes on the
        # PREVIOUS non-empty line). R69-IC1: the window is FOUR lines —
        # a blank line between the statement and the next token eats a
        # step (rustc's arrow can point past it: polars-0010's
        # `use std::hash::Hash` sat 3 lines back with a blank between).
        for i in range(target_idx, max(target_idx - 4, -1), -1):
            if i < len(lines) and lines[i].rstrip():
                candidate_line = lines[i].rstrip()
                if not candidate_line.endswith(";") and not candidate_line.endswith("{") \
                        and not candidate_line.endswith("}") and not candidate_line.endswith(":") \
                        and not candidate_line.endswith(","):
                    # The cell keeps its own \r (the consensus twin's law):
                    # a CRLF file stays CRLF end to end.
                    lines[i] = candidate_line + ";" + (
                        "\r" if lines[i].endswith("\r") else "")
                    repaired = "\n".join(lines)
                    break

    elif category == "missing_close_brace":
        # Try _try_balance_braces first (handles the common unclosed-block case).
        from capybase.verification import _try_balance_braces, _brace_imbalance_line
        if _brace_imbalance_line(spliced, _lang) is not None:
            bal = _try_balance_braces(spliced, _lang)
            if bal is not None and _brace_imbalance_line(bal, _lang) is None:
                repaired = bal

    elif category == "extra_close_brace" and target_idx is not None:
        # The line gcc points at is the extra '}'. Remove it if it's a
        # brace-only line.
        if target_idx < len(lines) and lines[target_idx].strip() == "}":
            del lines[target_idx]
            repaired = "\n".join(lines)
        else:
            # R68-IC1 (duckdb-0094, TRIAL-R68): a stray '}' that CLOSED
            # the scope makes gcc point at the NEXT line instead —
            # "expected unqualified-id before ..." / "expected
            # declaration before ..." — one line LATE. Walk back to the
            # nearest stray '}' within 3 lines: a '}'-ONLY line is
            # deleted whole; a line LEADING with the brace glued to the
            # next statement (the splice joining a newline-less merge:
            # '}\tif (...) {') loses the brace and keeps the statement.
            # The shared brace-balance validation below declines a
            # wrong pick (deleting a LEGITIMATE closer leaves the
            # imbalance in place) and the caller's verify loop is the
            # outer safety, exactly as for every other hypothesis here.
            for _i in range(target_idx, max(target_idx - 4, -1), -1):
                if _i < 0 or _i >= len(lines):
                    continue
                if lines[_i].strip() == "}":
                    del lines[_i]
                    repaired = "\n".join(lines)
                    break
                if lines[_i].startswith("}"):
                    # single-token deletion: ONLY the brace char goes,
                    # everything after it (the tab, the statement)
                    # stays byte-honest
                    lines[_i] = lines[_i][1:]
                    repaired = "\n".join(lines)
                    break

    elif category == "stray_character" and target_idx is not None:
        # gcc reports: "stray '@' in program" or "stray '\200' in program"
        # (octal for bytes it cannot print). Extract the SPECIFIC character
        # and remove ONLY its first occurrence on the target line — the
        # one parse (_stray_from_message) and the cell-finding rule
        # (_remove_stray_cell) the header-cap ladder's helper reads too: a
        # byte above 177 is found by the character it stands in, a lone one
        # by its surrogate cell.
        #
        # The prior implementation stripped ALL non-ASCII bytes, corrupting
        # legitimate UTF-8 (e.g. "café" in comments). This targeted version
        # removes only the character gcc identified as stray, preserving all
        # other content. Safe because the stray char is in CODE context (gcc
        # doesn't flag chars inside properly-terminated string literals).
        from capybase.verification import (
            _remove_stray_cell, _stray_from_message,
        )
        _found = _stray_from_message(msg)
        if _found is not None and target_idx < len(lines):
            # Remove the FIRST occurrence only. If the char appears in a
            # string/comment context, the whole-file re-validation will
            # catch any corruption.
            _fixed = _remove_stray_cell(lines[target_idx], _found[1])
            if _fixed is not None:
                lines[target_idx] = _fixed
                repaired = "\n".join(lines)

    elif category == "unterminated_literal" and target_idx is not None:
        # Add the missing closing quote. gcc reports the line where the
        # literal starts (or ends without termination).
        if target_idx < len(lines):
            line = lines[target_idx]
            # The cell's carriage return, when it carries one: what the arm
            # appends goes BEFORE it. Appended after it, the closing quote
            # landed on the far side of the return and the literal stayed
            # unterminated.
            _cr = "\r" if line.endswith("\r") else ""
            _cell = line[:-1] if _cr else line
            # Strip line comments before counting quotes — a `'` or `"`
            # inside a // comment (e.g. `// don't`) must not trigger a
            # stray quote append.
            _comment_pos = _cell.find("//")
            _code_part = _cell[:_comment_pos] if _comment_pos >= 0 else _cell
            for q in ('"', "'", "*/"):
                count = 0
                i = 0
                while i < len(_code_part):
                    if _code_part[i] == "\\" and i + 1 < len(_code_part):
                        i += 2
                        continue
                    if _code_part[i:i+len(q)] == q:
                        count += 1
                        i += len(q)
                        continue
                    i += 1
                if q in ("*/",):
                    # Block comment close
                    if "/*" in _cell and "*/" not in _cell:
                        lines[target_idx] = _cell + " */" + _cr
                        repaired = "\n".join(lines)
                        break
                elif count % 2 == 1:
                    lines[target_idx] = _cell + q + _cr
                    repaired = "\n".join(lines)
                    break

    elif category == "duplicate_entity" and target_idx is not None:
        # Remove the second occurrence of the duplicate (the line gcc points
        # at is the redefinition — remove that line and any immediately
        # following body lines up to the next blank line or closing brace).
        if target_idx < len(lines):
            # Conservative: just remove the single redefinition line. The
            # caller's verify loop will catch it if more needs removing.
            del lines[target_idx]
            repaired = "\n".join(lines)

    # Validate: the repair must produce brace-balanced output.
    if repaired is None:
        return None
    if category == "missing_semicolon":
        # R69-IC1: a ';' insertion cannot touch braces — validate
        # EQUIVALENCE instead (the raw brace delta must be unchanged).
        # The absolute C-shaped balance check can misread rust content
        # (raw strings, lifetimes), and the rust admission is exactly
        # the one-token class where equivalence is the honest law.
        if (repaired.count("{") - repaired.count("}")
                != spliced.count("{") - spliced.count("}")):
            return None
    elif not _braces_balanced(repaired, _lang):
        return None  # repair introduced a new imbalance → unsafe

    # Return as a whole-file unit (same pattern as brace repair).
    wf_unit = unit.model_copy(update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id) or unit.unit_id) + ":ccfix",
        unit_id=unit.unit_id,
        model_name=getattr(_old_cand, "model_name", "deterministic") or "deterministic",
        resolved_text=repaired,
        prompt_version="deterministic_cc_repair",
        provenance="deterministic_cc_repair",
        self_reported_confidence=0.0,
        explanation=f"deterministic cc repair ({category} at line {error_line})",
    )
    return [(wf_unit, wf_cand)]

def _dup_eradication_regions(lines: list[str], name: str) -> list[tuple[int, int]]:
    """Find definition-shaped regions of ``name`` in a spliced C/C++ buffer.

    A region is either a brace-balanced block whose header line defines
    ``name`` (function/method/ctor/class — the name is preceded by a type or
    qualifier path and followed by ``(``, or introduced by class/struct), or
    a single-line variable definition (``<type> name = ...;``). Mere
    references — call statements, ``x = name(...)``, member access — do not
    start regions. Returns (start, end) line-index pairs, 0-based, inclusive.
    """
    from capybase.verification import _mask_strings_and_comments

    # The plan's symbol boundary: a name that ends in an operator
    # (operator+) satisfies no trailing word boundary, and its regions
    # were never found.
    word = symbol_pattern(name)
    regions: list[tuple[int, int]] = []
    n = len(lines)
    # the header scan and the brace walk read the MASKED grid (strings
    # and every comment form blanked, length-preserving) — the old
    # `split("//")` kept string and /* */ braces: a duplicate carrying
    # `"}"` truncated its region and the eradication (whose gate
    # RR40-33 widened) silently declined
    masked = _mask_strings_and_comments("\n".join(lines), "c").split("\n")
    i = 0
    while i < n:
        code = masked[i]
        if not word.search(code):
            i += 1
            continue
        stripped = code.strip()
        # Definition-shaped headers:
        #   <type-or-qualifiers> name ( ... )   — function/method/ctor
        #   (class|struct) name                 — type definition
        #   <type> name (=|[|;)                 — variable definition
        is_fn_def = bool(re.search(
            rf"^[A-Za-z_][\w:<>~,&*\s]*\b{re.escape(name)}\s*\(", stripped))
        is_type_def = bool(re.match(
            rf"(?:class|struct)\s+{re.escape(name)}\b", stripped))
        is_var_def = bool(re.match(
            rf"(?:[A-Za-z_][\w:<>]*[\s*\[\]]+)+"
            rf"(?:const\s+|static\s+|constexpr\s+|inline\s+|extern\s+)*"
            rf"{re.escape(name)}\s*(?:=|\[|;)", stripped))
        if is_fn_def or is_type_def:
            if stripped.endswith(";"):
                i += 1
                continue  # forward declaration, not a definition
            # Expand to the balanced-brace block starting at/below this line.
            depth = 0
            opened = False
            j = i
            while j < n:
                _c = masked[j]
                depth += _c.count("{") - _c.count("}")
                if _c.count("{"):
                    opened = True
                if opened and depth <= 0:
                    break
                if not opened and _c.rstrip().endswith(";"):
                    # Signature-only header (body on next lines is still
                    # possible; keep scanning) — but a ';' before any '{'
                    # means a declaration: abandon.
                    break
                j += 1
            if opened and depth <= 0 and j < n:
                regions.append((i, j))
                i = j + 1
                continue
            i += 1
        elif is_var_def:
            regions.append((i, i))
            i += 1
        else:
            i += 1
    return regions

def _detect_side_collapse(
    base_text: str, current_text: str, replayed_text: str, buffer: str,
) -> dict | None:
    """Detect that a merged buffer is one side VERBATIM in a both-rewrite file.

    The sea-orm-0027 class: both sides rewrote substantially (churn ratio far
    below the wholesale band, so no side-pick regime applies), the oracle is a
    woven merge, but the model returned one side unchanged — a silent drop of
    the other side's entire rewrite. Runtime-detectable without the oracle:
    the buffer's line content is >= 0.9 contained in one side while <= 0.1 of
    the OTHER side's new (changed-vs-base) lines survive.

    Returns the detection dict (collapsed_to, containment figures, churn
    context) or None. Conservative: only fires OUTSIDE the wholesale band
    (>= 0.90 owns verbatim picks) and only when BOTH sides churned >= 25% of
    base — corpus-calibrated; below that, legit winner-verbatim oracles
    overlap the shape (79 corpus cases with oracle ~= winner at ratio < 0.90;
    their losers churn far less), so churn mass is the discriminator.
    """
    from capybase.merge_intent import _ws_norm, full_file_context

    ctx = full_file_context(base_text, current_text, replayed_text)
    if ctx["churn_ratio"] >= 0.90:
        return None
    # Both sides must have REWRITTEN: >= 25% of base AND >= 20 lines each.
    # The absolute floor matters more than it looks: on a 6-line file a
    # 2-line edit is 33% of base — a value conflict, not a rewrite, and a
    # reused/one-sided resolution of it is routinely correct (the exact-reuse
    # loop's fixture). sea-orm-0027: 147/279 changed lines.
    floor = max(0.25 * max(ctx["base_lines"], 1), 20)
    if ctx["current_churn"] < floor or ctx["replayed_churn"] < floor:
        return None

    # The house line key (token-preserving), not a fused join: these four
    # sets measure whether a line IS one side's line, and a fused join
    # counted a line that differs at a token boundary as kept.
    def _lset(t: str) -> set[str]:
        return {_ws_norm(ln) for ln in t.splitlines() if ln.strip()}

    buf, cs, rs, bs = (_lset(buffer), _lset(current_text),
                       _lset(replayed_text), _lset(base_text))
    if not buf or not cs or not rs:
        return None
    in_cur = len(buf & cs) / len(buf)
    in_rep = len(buf & rs) / len(buf)
    cur_new, rep_new = cs - bs, rs - bs
    rep_kept = len(buf & rep_new) / max(len(rep_new), 1)
    cur_kept = len(buf & cur_new) / max(len(cur_new), 1)
    collapsed = None
    if in_cur >= 0.90 and rep_kept <= 0.10:
        collapsed = "current"
    elif in_rep >= 0.90 and cur_kept <= 0.10:
        collapsed = "replayed"
    if collapsed is None:
        return None
    # TRIAL-R39: a PURE-DELETION loser (no new lines) is dropped only if
    # its deletions are; kept=0/0 fired on clickhouse-0013's oracle itself
    _lost = cs if collapsed == "replayed" else rs
    if not (_lost - bs) and len((bs - _lost) - buf) >= 0.9 * len(bs - _lost):
        return None
    return {
        "collapsed_to": collapsed,
        "buffer_in_current": round(in_cur, 4),
        "buffer_in_replayed": round(in_rep, 4),
        "current_new_kept": round(cur_kept, 4),
        "replayed_new_kept": round(rep_kept, 4),
        "churn_ratio": ctx["churn_ratio"],
        "current_churn": ctx["current_churn"],
        "replayed_churn": ctx["replayed_churn"],
        "base_lines": ctx["base_lines"],
    }

def _phase2_fallback_build_cmd(pre_continue: str, *, enabled: bool = True) -> str:
    """The pre_continue command used as the Phase-2 build gate, if it IS a build.

    Phase-2's build check prefers the per-file target template (one TU, fast,
    no sibling noise). When no template exists, the pre_continue command is
    the only build available — but only when it actually builds (make /
    cmake --build / configure && make). ``true``, py_compile, and pytest are
    not builds: falling back to them would waste a subprocess or, worse,
    "pass" a gate that never compiled anything. Compound commands are
    recognized by their build words (``./configure && make -j4`` contains
    ``make``).
    """
    gate = (pre_continue or "").strip()
    if not enabled or not gate or gate == "true":
        return ""
    words = {w.strip("./;&|") for w in gate.split()}
    if words & {"make", "cmake", "ninja", "meson", "scons"}:
        return gate
    return ""

def _py_dup_eradication_regions(
        name: str, source: str, kind: str | None = None,
) -> "list[tuple[int, int]] | None":
    """Definition regions of ``name`` in a PYTHON spliced buffer, by the
    SAME authority as the validator (stdlib ast; S30-22 — the python
    half of the dup-family answer).

    ``_py_duplicate_definitions`` (the duplicate_definition validator's
    own finder) reports per-scope (kind, name) collisions with every
    colliding definition's line; this expands each colliding line to
    its full statement region (``node.lineno .. node.end_lineno`` —
    decorators excluded, so a decorated victim that would orphan its
    decorator fails the parse rail downstream). No parallel regex
    scanner to drift from the validator's semantics; references
    (calls, member access, RHS uses) never appear in the finder's
    collisions, so they never form regions. Returns 0-based inclusive
    (start, end) pairs sorted, ``[]`` when the name is not duplicated,
    or None when the buffer doesn't parse (the syntax gate's
    territory, not this rung's)."""
    import ast as _ast_du
    from capybase.verification import _py_duplicate_definitions
    try:
        tree = _ast_du.parse(source)
    except (SyntaxError, ValueError):
        return None
    dupes = _py_duplicate_definitions(source)
    if not dupes:
        return []
    dupe_linenos: set[int] = set()
    for k, n, linenos in dupes:
        if n == name and (kind is None or k == kind):
            dupe_linenos.update(linenos)
    if not dupe_linenos:
        return []
    regions: list[tuple[int, int]] = []
    for node in _ast_du.walk(tree):
        if not isinstance(node, (_ast_du.FunctionDef,
                                 _ast_du.AsyncFunctionDef,
                                 _ast_du.ClassDef, _ast_du.Assign,
                                 _ast_du.AnnAssign)):
            continue
        end = getattr(node, "end_lineno", None) or node.lineno
        if isinstance(node, (_ast_du.FunctionDef, _ast_du.AsyncFunctionDef,
                             _ast_du.ClassDef)):
            if (getattr(node, "name", "") == name
                    and node.lineno in dupe_linenos):
                regions.append((node.lineno - 1, end - 1))
        else:
            targets = (list(node.targets) if isinstance(node, _ast_du.Assign)
                       else ([node.target] if node.target else []))
            if (any(isinstance(tg, _ast_du.Name) and tg.id == name
                    for tg in targets)
                    and node.lineno in dupe_linenos):
                regions.append((node.lineno - 1, end - 1))
    regions.sort()
    return regions

def _py_name_def_count(name: str, source: str) -> int:
    """How many times ``name`` is DEFINED in a python buffer (defs,
    classes, bare-name assignments — S30-22's survivor check)."""
    import ast as _ast_dc
    try:
        tree = _ast_dc.parse(source)
    except (SyntaxError, ValueError):
        return 0
    n = 0
    for node in _ast_dc.walk(tree):
        if isinstance(node, (_ast_dc.FunctionDef, _ast_dc.AsyncFunctionDef,
                             _ast_dc.ClassDef)):
            if getattr(node, "name", "") == name:
                n += 1
        elif isinstance(node, (_ast_dc.Assign, _ast_dc.AnnAssign)):
            targets = (list(node.targets) if isinstance(node, _ast_dc.Assign)
                       else ([node.target] if node.target else []))
            if any(isinstance(tg, _ast_dc.Name) and tg.id == name
                   for tg in targets):
                n += 1
    return n

def _try_duplicate_eradication_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
    journal=None,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """Skeleton-aware eradication of duplicate definitions (sprint-18 WS1).

    gcc's ``redefinition of 'X'`` on a merged C/C++ file is the classic
    merge-splice defect: the resolution kept a pre-merge definition of X AND
    emitted the other side's, so X now exists twice. The single-line cc
    repair can only drop the redefinition HEADER (leaving an orphaned body),
    and the whole-file side portfolio throws away every other unit's correct
    merge to fix one duplicated entity.

    This repair deletes exactly ONE definition region of the compiler-named
    entity in the spliced buffer:

    - locate both definition regions (``_dup_eradication_regions``);
    - if the two are textually identical → delete the second (pure echo);
    - else if exactly one region's text appears verbatim in the pre-merge
      file → delete THAT one (the kept-base copy; the freshly generated
      definition is the merge's intent);
    - otherwise decline — an overload, a moved definition, or a genuine
      semantic divergence is the LLM's call, not ours.

    Safe by construction: acts only on the compiler-named entity, requires
    exactly two regions, deletes a region whose content provably survives
    elsewhere, and the caller's whole-file loop re-validates the result.

    S30-22: the PYTHON half — the duplicate_definition validator (stdlib
    ast, per-scope) is the diagnostic authority, and the region finder
    is the validator's own finder expanded to statement regions; the
    victim rules are unchanged; the rail is the parse plus the
    survivor-is-unique re-check. Declines journal through the optional
    ``journal`` callback (the gcc-fixit precedent) — the reasons are
    M12-2's negative entries.
    """
    from capybase.conflict_model import CandidateResolution as _CR

    def _decl(reason: str):
        if journal is not None:
            try:
                journal("dup_eradication_declined", {"reason": reason})
            except Exception:  # noqa: BLE001 — observability is best-effort
                pass
        return None

    if fault_idx < 0 or fault_idx >= len(accepted):
        return _decl("fault_idx_out_of_range")
    unit, _old_cand = accepted[fault_idx]
    _lang = (unit.language or "").strip().lower()
    _is_py = _lang == "python"
    if not _is_py and not is_c_family(unit.language):
        # the mechanism_considered vocabulary's own spelling of the reason
        from capybase.mechanism_attempt import REASON_UNSUPPORTED_LANGUAGE
        return _decl(REASON_UNSUPPORTED_LANGUAGE)
    # Entity name from the diagnostic: gcc/clang quote it after
    # "redefinition of" (possibly with return type / params — take the
    # identifier before any '(' and drop type tokens).
    name = None
    kind = None
    for f in failures:
        msg = getattr(f, "message", "") or ""
        # S30-22: the python validator's own shape —
        # "line N: variable 'X' defined more than once ..." — names the
        # entity AND its kind in one match. R71-IC2 (prusaslicer-0012):
        # METHOD joins the kind list — the C++ duplicate validator's
        # phrasing ("method 'custom_options' defined more than once")
        # declined no_name_in_diagnostic while the adjudication was
        # asking for exactly this eradication.
        _pm = re.search(
            r"\b(variable|function|class|method)\s+[`']([A-Za-z_]\w*)`?", msg)
        if _pm:
            kind = _pm.group(1)
            name = _pm.group(2)
            break
        # S30-156a: gcc 15 quotes names with Unicode curly quotes
        # ('class duckdb::KeywordMatcher' — duckdb-0143's diagnostic);
        # the ASCII-only pattern declined with no_name_in_diagnostic
        # and the duplicate-specific rung never engaged.
        # TRIAL-R100-a (php-0232): gcc's REDECLARATION spelling —
        # "redeclaration of 'clisock' with no linkage" (a local
        # variable declared twice in one scope) — was outside the
        # pattern, and the rung declined no_name_in_diagnostic on the
        # one error class it exists to fix, on a buffer that was the
        # oracle at sim 1.00. Both verbs share one alternation.
        m = (re.search(
             r"re(?:definition|declaration) of\s+"
             r"['\u2018\u201c]([^'\u2019\u201d]+)['\u2019\u201d]",
             msg)
             or re.search(
                 r"re(?:definition|declaration) of\s+'([^']+)'", msg)
             or re.search(
                 r"re(?:definition|declaration) of\s+([A-Za-z_][\w:]*)",
                 msg))
        if m:
            quoted = m.group(1).split("(")[0].strip()
            toks = [t for t in quoted.split() if t] or [quoted]
            cand_name = toks[-1]
            # Preserve C++ operator names like operator<<, operator>>, operator*,
            # operator&, operator~ instead of stripping them down to "operator".
            if not cand_name.rsplit("::", 1)[-1].startswith("operator"):
                cand_name = cand_name.strip("~&*<>")
            if cand_name and not cand_name[0].isdigit():
                name = cand_name
                break
    if not name:
        return _decl("no_name_in_diagnostic")
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        return _decl("splice_exception")
    lines = spliced.split("\n")
    if _is_py:
        regions = _py_dup_eradication_regions(name, spliced, kind=kind)
        if regions is None:
            return _decl("assembly_unparseable")
    else:
        regions = _dup_eradication_regions(lines, name)
        # S30-156a (the 0143 re-run's completion): gcc reports the
        # QUALIFIED name (‘class duckdb::KeywordMatcher’) while the
        # buffer defines the class UNQUALIFIED inside its namespace —
        # the qualified search found zero regions (region_count_0 on
        # the re-run's snapshots, which carry `class KeywordMatcher`
        # at exactly the cited lines). Retry with the unqualified
        # tail; every downstream rail (exactly-two regions, the
        # verbatim-in-original victim rule, the survivor re-check,
        # brace balance) applies unchanged to the tail's regions.
        if len(regions) != 2 and "::" in name:
            regions = _dup_eradication_regions(
                lines, name.split("::")[-1])
            if len(regions) == 2:
                name = name.split("::")[-1]
    if len(regions) != 2:
        return _decl(f"region_count_{len(regions)}")

    def _text(r: tuple[int, int]) -> str:
        return "\n".join(lines[r[0]:r[1] + 1])

    def _wsnorm(t: str) -> str:
        # Whitespace-insensitive form: two definitions that differ only in
        # indentation/spacing/blank lines are the SAME code (S28-142: both
        # units freshly generated the same helper and formatting drifted
        # in one — a pure echo, not a semantic divergence).
        return "".join(t.split())

    t1, t2 = _text(regions[0]), _text(regions[1])
    victim = None
    diag = ""
    if _wsnorm(t1) == _wsnorm(t2):
        victim = regions[1]
        diag = "identical duplicate"
    elif t1 in original and t2 not in original:
        victim = regions[0]
        diag = "region 1 is the pre-merge copy"
    elif t2 in original and t1 not in original:
        victim = regions[1]
        diag = "region 2 is the pre-merge copy"
    if victim is None:
        return _decl("semantic_divergence")
    new_lines = lines[:victim[0]] + lines[victim[1] + 1:]
    repaired = "\n".join(new_lines)
    # The canonical marker test, per line (the exact-7 law): a longer
    # same-character run is a banner — content, it declines nothing — and
    # the diff3 base marker, which the hand-rolled pair did not know,
    # declines with the opener and the closer.
    from capybase.adapters.parsers import is_marker_line
    if any(is_marker_line(ln) in ("<<<<<<<", "|||||||", ">>>>>>>")
           for ln in repaired.splitlines()):
        return _decl("markers_in_repaired")
    if _is_py:
        # The python rail is the parse itself — a removed region that
        # breaks indentation or orphans a decorator fails here.
        from capybase.verification import _py_compile_clean as _pyc_du
        if not _pyc_du(repaired):
            return _decl("repaired_unparseable")
        from capybase.verification import (
            _py_duplicate_definitions as _pdd_du,
        )
        _dupes_after = _pdd_du(repaired)
        if _dupes_after is None:
            return _decl("repaired_unparseable")
        if any(n == name and (kind is None or k == kind)
               for k, n, _ls in _dupes_after):
            return _decl("duplicate_persists")
        if _py_name_def_count(name, repaired) < 1:
            return _decl("survivor_absent")
    else:
        if not _braces_balanced(repaired, unit.language):
            return _decl("braces_unbalanced")
        # The surviving definition must still be present: by the same
        # symbol boundary the regions were found with.
        survivor = symbol_pattern(name)
        if sum(1 for ln in new_lines
               if survivor.search(ln.split("//")[0])) < 1:
            return _decl("survivor_absent")
    wf_unit = unit.model_copy(update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = _CR(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id) or unit.unit_id) + ":dupfix",
        unit_id=unit.unit_id,
        model_name=getattr(_old_cand, "model_name", "deterministic") or "deterministic",
        resolved_text=repaired,
        prompt_version="deterministic_dup_eradication",
        provenance="deterministic_dup_eradication",
        self_reported_confidence=0.0,
        explanation=(f"duplicate-definition eradication: removed the "
                     f"'{name}' copy at lines {victim[0] + 1}-{victim[1] + 1} ({diag})"),
    )
    return [(wf_unit, wf_cand)]

def _find_lcs_insertion_point(
    candidate_lines: list[str],
    missing_line: str,
    base_lines: list[str],
    error_line: int | None,
) -> int | None:
    """Find the best position to re-insert a dropped common line.

    Uses 2-line context matching: find where the missing line appears in the
    base, take its ±2 surrounding lines as context, and find the position in
    the candidate where that context best matches. Falls back to the error
    line, then to the first position where the preceding line matches.
    """
    # Find the missing line's position in the base.
    base_positions = [i for i, l in enumerate(base_lines) if l == missing_line]
    if not base_positions:
        # Not in base — use the error line as fallback.
        return (error_line - 1) if error_line else None

    base_pos = base_positions[0]
    # Extract 2 lines of context from the base around the missing line.
    ctx_before = base_lines[max(0, base_pos - 2):base_pos]
    ctx_after = base_lines[base_pos + 1:base_pos + 3]

    # Score each position in the candidate by how well the surrounding
    # context matches the base context. Higher score = better match.
    best_pos = None
    best_score = -1
    for i in range(len(candidate_lines) + 1):
        score = 0
        # Check lines before position i.
        for j, ctx_line in enumerate(reversed(ctx_before)):
            idx = i - 1 - j
            if 0 <= idx < len(candidate_lines) and candidate_lines[idx] == ctx_line:
                score += 1
            else:
                break
        # Check lines after position i.
        for j, ctx_line in enumerate(ctx_after):
            idx = i + j
            if 0 <= idx < len(candidate_lines) and candidate_lines[idx] == ctx_line:
                score += 1
            else:
                break
        if score > best_score:
            best_score = score
            best_pos = i

    # Only accept if we found at least 1 matching context line.
    if best_score > 0:
        return best_pos
    # Fall back to the error line.
    return (error_line - 1) if error_line else None

def _is_modification_duplicate(line: str, base_lines: set[str],
                              cand_lines: set[str]) -> bool:
    """True if `line` is a modified version of a base line that the
    candidate already has a DIFFERENT modified version of."""
    # Extract the assignment target: "B = 200" → "B", "int x = 1;" → "x"
    # Try simple pattern: IDENT = ... (variable assignment)
    m = re.match(r'\s*(?:\w+\s+)*(\w+)\s*=', line)
    if not m:
        return False  # not an assignment — can't be a modification duplicate
    var_name = m.group(1)
    # Check if base has a line assigning to the same variable
    for bl in base_lines:
        bm = re.match(r'\s*(?:\w+\s+)*(\w+)\s*=', bl)
        if bm and bm.group(1) == var_name:
            # Base has this variable. Check if candidate already has it.
            for cl in cand_lines:
                cm = re.match(r'\s*(?:\w+\s+)*(\w+)\s*=', cl)
                if cm and cm.group(1) == var_name:
                    return True  # candidate already has a version → don't restore
    return False


#: Visibility/storage qualifiers ahead of a declaration keyword (Rust
#: ``pub(crate) unsafe``, C#/Java ``public static``, TS ``export``).
_RESTORE_DECL_QUAL_RE = re.compile(
    r"(?:pub(?:\s*\([^)]*\))?|private|protected|internal|public|static|"
    r"const|final|abstract|override|virtual|inline|async|unsafe|default|"
    r"sealed|export|extern(?:\s+\"[^\"]*\")?)\s+")
_RESTORE_DECL_HEAD_RE = re.compile(
    r"(fn|def|func|function|trait|struct|enum|union|class|interface|impl|"
    r"type|module)\s+([A-Za-z_]\w*)")


def _decl_identity(line: str) -> tuple[str, str] | None:
    """(keyword, name) when ``line`` is a declaration head — TRIAL-R41
    fix 8's (name, declaration keyword) identity in line-scan form (the
    restores see fragments, not parse trees). None otherwise; C-style
    return-type heads (``int f(void)``) carry no keyword and are left to
    the punctuation-family leg."""
    s = line.strip()
    while True:
        m = _RESTORE_DECL_QUAL_RE.match(s)
        if not m:
            break
        s = s[m.end():]
    m = _RESTORE_DECL_HEAD_RE.match(s)
    return (m.group(1), m.group(2)) if m else None


def _punct_core(line: str) -> str:
    return line.strip().rstrip(";,").rstrip()


#: RR43-04 (RF-889): the HEAD languages with legal overloading —
#: TypeScript/JavaScript (function overloads, interface declaration
#: merging), Java/C# (method overloading). There a same-name variant
#: declaration is LEGAL, so the (keyword, name) identity leg must not
#: block the restore (a dropped overload never came back); only the
#: exact-signature punctuation-family leg may. Everywhere else — Rust's
#: trait signatures (sea-orm-0027, the leg's origin), C, Go, unknown —
#: a repeated declaration head is an error and identity blocks (the
#: fail-soft direction: coverage lost, nothing corrupted).
_OVERLOADING_HEAD_LANGS = frozenset({
    "typescript", "ts", "tsx", "javascript", "js", "jsx", "mjs",
    "java", "c#", "cs", "csharp", "f#", "fsharp",
})


def _head_language_overloads(language: str | None) -> bool:
    return (language or "").lower() in _OVERLOADING_HEAD_LANGS


#: a block comment that closes the line: a trailing comment, as a ``//``
#: or ``#`` one is
_TRAILING_BLOCK_COMMENT = re.compile(r"/\*.*\*/\s*$")


@functools.lru_cache(maxsize=8192)
def _comment_core(line: str, language: "str | None") -> str:
    """``line`` as a line of code: without a trailing comment, with the
    whitespace at its ends off. A ``/* ... */`` that closes the line is a
    trailing comment as a ``//`` or ``#`` one is. Either is found on a copy
    with the string literals blanked, so an opener inside a string is text.
    The whitespace inside the line stays: it is text too."""
    from capybase.adapters.abstract_parser import _STRING_LIT_RE
    from capybase.adapters.string_lexer import _RAW_STRING_RE

    stripped = line.strip()
    blanked = _RAW_STRING_RE.sub(lambda mm: " " * len(mm.group(0)), stripped)
    blanked = _STRING_LIT_RE.sub(lambda mm: " " * len(mm.group(0)), blanked)
    found = _TRAILING_BLOCK_COMMENT.search(blanked)
    if found is not None:
        stripped = stripped[:found.start()].rstrip()
    return _strip_trailing_comment(stripped, language=language).strip()


#: Languages whose lines say one thing however their tokens are spaced: no
#: rule of the language reads the whitespace between tokens. Python is not
#: here — its indentation is its block structure — and a language not named
#: keeps the three identities below and gains no fourth. The catalog's
#: languages only: a path the repo reads as no language never arrives here.
_FREE_FORM_LANGS = frozenset({
    "c", "cpp", "rust", "go", "java", "javascript", "typescript",
    "csharp", "swift", "kotlin", "dart", "scala", "objc",
})


def _free_form(language: str | None) -> bool:
    return canonical_language(language) in _FREE_FORM_LANGS


@functools.lru_cache(maxsize=8192)
def _token_core(line: str, language: "str | None") -> tuple:
    """``line`` as its tokens: identifiers, numbers, runs of punctuation and
    whole string literals, with the whitespace between them gone and a
    trailing comment with them. A line with no token has none.

    A run of punctuation is one token as the line spaces it — ``[(`` and
    ``[ (`` are two readings — so no operator is split or joined by a
    guess at the language's grammar: a spacing variant inside a run is
    not this identity, and its line is restored as before."""
    return tuple(_code_tokens(_comment_core(line, language)))


def _restore_would_duplicate(line: str, cand_lines,
                             language: str | None = None) -> bool:
    """True when the candidate ALREADY carries a variant of ``line``.

    IC2 (TRIAL-R42, sea-orm-history-0027): the post-accept restore
    re-inserted current's ``fn try_get(...) -> Result<Self, DbErr>;``
    beside the model's merged ``fn try_get(...) -> Result<Self,
    TryGetError>;`` — two ``fn try_get`` in one trait. The line differs
    from base's only by its ``;`` (base's clause continues on ``where
    Self: Sized;``), so it read as a one-side ADDITION; brace balance
    cannot see a duplicate and ``_is_modification_duplicate`` only
    parses assignment targets. Three identities block a restore:

    - the DECLARATION: ``line`` declares (keyword, name) and so does a
      candidate line;
    - the PUNCTUATION FAMILY: a candidate line equals ``line`` up to
      trailing ``;``/``,`` — the existing exact "already present" check,
      punctuation-insensitive (``process(config)`` beside
      ``process(config);`` runs the call twice);
    - the COMMENT FAMILY: a candidate line is the same line of code, the
      same up to the whitespace at its ends and a trailing comment. Both
      sides wrote ``#endif /* NAME */`` and the answer ``#endif``: the
      commented line read as dropped, was inserted above the answer's
      own, and the whole-file gate refused a valid answer for the second
      close (``_comment_core``);

    - the TOKENS: in a language that reads no whitespace between tokens
      (``_FREE_FORM_LANGS``), a candidate line is the same tokens —
      string literals whole, so their inner text is exact. The macro
      list upstream rewrote with its own spacing held each entry again
      in the other side's spacing: an aligned backslash, a space before
      the parenthesis. None of the three identities above saw it, four
      entries were put back beside their own near-copies, and the build
      failed on the redeclaration (libuv-history-0082). A line inside a
      multi-line literal reads by its words here too: one the answer
      dropped is then left out, as an exact copy anywhere already is.

    A dropped line with NO variant in the candidate is untouched — the
    coverage mandate stands (a side's modification the merge lost is
    still restored)."""
    ident = _decl_identity(line)
    if (ident is not None
            and not _head_language_overloads(language)
            and any(_decl_identity(c) == ident for c in cand_lines)):
        return True
    core = _punct_core(line)
    if core and any(_punct_core(c) == core for c in cand_lines):
        return True
    code = _comment_core(line, language)
    if code and any(_comment_core(c, language) == code for c in cand_lines):
        return True
    tokens = _token_core(line, language)
    return (bool(tokens) and _free_form(language)
            and any(_token_core(c, language) == tokens for c in cand_lines))

def _try_restore_common_lines(
    candidate_text: str,
    base_text: str,
    current_text: str,
    replayed_text: str,
    language: str | None,
    decline: list | None = None,
) -> str | None:
    """Restore lines the candidate dropped — both side-common AND side-specific.

    A production-safe deterministic post-processor:
    1. Lines common to BOTH sides (agreed additions) → always safe to restore.
    2. Lines specific to ONE side → restore only if the other side didn't
       delete or replace them (the other side's base still has the line or
       the line is a new addition not present in base).

    Lines are re-inserted at the best-matched position via LCS context.
    A trial is kept when it is brace-balanced, or when both sides leave
    the block at one net depth and the trial leaves it at the same depth
    with no line of it closing what nothing opened: a region whose sides
    open or close a construct is never balanced on its own, and it used
    to get no restore at all. The answer's own depth is no reference —
    it may be the slip.

    Returns the repaired text, or None if no restoration was possible.

    ``decline`` (a list) receives one record when lines were dropped and
    none restored — ``{"dropped", "unbalanced", "no_position",
    "dead_code_refused"}``: how many lines the answer lacked, for how
    many every trial failed the brace-balance check, for how many no
    side offered an insertion point, and for how many a side offered one
    and the dead-code guard refused it. An answer off by a brace itself
    fails every trial (the
    fmt-history-0005 slip); that was the same silent None as nothing
    dropped. Nothing is recorded when nothing was dropped or a line was
    restored."""
    from capybase.brace_depth import net_brace_depth

    # the net depth both sides leave the block at, when they agree on it
    _cur_depth = net_brace_depth(current_text or "", language)
    _sides_depth = (
        _cur_depth
        if ((current_text or "").strip() and (replayed_text or "").strip()
            and _cur_depth == net_brace_depth(replayed_text or "", language)
            and _cur_depth != 0)
        else None)

    def _trial_keeps_the_depth(trial: str) -> bool:
        if not _sides_depth:
            return False
        if _sides_depth > 0:
            return _braces_balanced(trial + "\n" + "}" * _sides_depth, language)
        return _braces_balanced("{" * -_sides_depth + "\n" + trial, language)

    cur_set = set((current_text or "").split("\n"))
    rep_set = set((replayed_text or "").split("\n"))
    base_set = set((base_text or "").split("\n"))
    common_lines = cur_set & rep_set

    # Side-specific additions: lines in one side but NOT in base
    cur_specific = cur_set - base_set - rep_set
    rep_specific = rep_set - base_set - cur_set

    cand_lines = candidate_text.split("\n")
    cand_stripped = {l.strip() for l in cand_lines}

    # Phase 1: restore common lines (both sides agreed)
    missing_common = sorted(
        l for l in common_lines if l.strip() and l.strip() not in cand_stripped
        and not _restore_would_duplicate(l, cand_lines, language)
    )
    # Phase 2: restore side-specific lines
    # For current-specific: the replayed side must NOT have deleted the base
    # line at the same position. Since these are additions (not in base),
    # the other side simply didn't add them — that's fine, the addition
    # is an obligation of the side that added it.
    # Safety: only restore if the line is a genuine addition (not in base)
    # AND not a closing brace or structural token.
    # CRITICAL: do NOT restore lines that are modifications of base lines
    # the candidate already has a different version of — that would create
    # duplicate definitions (e.g., candidate has "B = 200", don't restore
    # "B = 20" — they're different versions of the same base line "B = 2").
    _structural_skip = {"{", "}", "};", ")", "(", "};", "}; "}

    # RR57-62: sorted before the [:3]/[:2] caps — the SET-derived
    # order varied with PYTHONHASHSEED across processes (which lines
    # get restored was cross-run nondeterminism in a deterministic
    # rung).
    missing_cur_specific = sorted(
        l for l in cur_specific
        if l.strip() and l.strip() not in cand_stripped
        and l.strip() not in _structural_skip
        and not _is_modification_duplicate(l.strip(), base_set, cand_stripped)
        and not _restore_would_duplicate(l, cand_lines, language)
    )
    missing_rep_specific = sorted(
        l for l in rep_specific
        if l.strip() and l.strip() not in cand_stripped
        and l.strip() not in _structural_skip
        and not _is_modification_duplicate(l.strip(), base_set, cand_stripped)
        and not _restore_would_duplicate(l, cand_lines, language)
    )

    all_missing = missing_common[:3] + missing_cur_specific[:2] + missing_rep_specific[:2]
    if not all_missing:
        return None
    _n_dropped = _n_unbalanced = _n_no_position = _n_refused = 0

    context_sources = [
        (base_text or "").split("\n"),
        (current_text or "").split("\n"),
        (replayed_text or "").split("\n"),
    ]
    _jump_re = re.compile(r"^(?:return|break|continue|goto|throw|raise)\b")
    _boundary_re = re.compile(r"^(?:\}|case\b|default\s*:|[A-Za-z_]\w*\s*:|#)")

    def _creates_dead_code(cand_lines_now: list[str], pos: int,
                           ins_line: str) -> bool:
        s_ins = ins_line.strip()
        if not s_ins or s_ins.startswith(("//", "/*", "*", "#")) or _boundary_re.match(s_ins):
            return False
        ins_indent = len(ins_line) - len(ins_line.lstrip())
        # 1. Inserting live code immediately after an unconditional exit in
        # the same block makes the inserted line unreachable (php-history-0036).
        for prev in reversed(cand_lines_now[:pos]):
            ps = prev.strip()
            if not ps or ps.startswith(("//", "/*", "*", "#")):
                continue
            if (language == "python"
                    and (len(prev) - len(prev.lstrip())) > ins_indent):
                break
            if _jump_re.match(ps):
                return True
            break
        # 2. Inserting an unconditional exit ahead of live statements in the
        # same block makes the following statements unreachable.
        if _jump_re.match(s_ins):
            for nxt in cand_lines_now[pos:]:
                ns = nxt.strip()
                if not ns or ns.startswith(("//", "/*", "*", "#")):
                    continue
                if _boundary_re.match(ns):
                    break
                if (language == "python"
                        and (len(nxt) - len(nxt.lstrip())) < ins_indent):
                    break
                return True
        return False

    # Try restoring each missing line
    result = candidate_text
    # RR57-62: the restored line wears the CANDIDATE's convention — a
    # CRLF side's line shipped its trailing \r into an otherwise-LF
    # buffer (RR40-35's law, carried here).
    _cand_crlf = "\r\n" in (candidate_text or "")
    for line in all_missing:
        if _cand_crlf and "\r" not in line and line.strip():
            line = line + "\r"
        elif not _cand_crlf:
            line = line.rstrip("\r")
        cand_now = result.split("\n")
        if line.strip() in {l.strip() for l in cand_now}:
            continue  # already present (maybe from a previous iteration)
        if _restore_would_duplicate(line, cand_now, language):
            continue  # an earlier restore in this loop added its variant
        _n_dropped += 1
        _positioned = False
        _offered = False
        for ctx_lines in context_sources:
            best_pos = _find_lcs_insertion_point(
                cand_now, line, ctx_lines, error_line=None
            )
            if best_pos is not None and 0 <= best_pos <= len(cand_now):
                if _creates_dead_code(cand_now, best_pos, line):
                    # a position was offered: the guard, not the sides,
                    # is why this line is not restored
                    _offered = True
                    continue
                _positioned = True
                trial = list(cand_now)
                trial.insert(best_pos, line)
                candidate_trial = "\n".join(trial)
                if (_braces_balanced(candidate_trial, language)
                        or _trial_keeps_the_depth(candidate_trial)):
                    result = candidate_trial
                    break
        if result != "\n".join(cand_now):
            continue  # this line was restored
        if _positioned:
            _n_unbalanced += 1
        elif _offered:
            _n_refused += 1
        else:
            _n_no_position += 1
    if decline is not None and result == candidate_text and _n_dropped:
        decline.append({"dropped": _n_dropped, "unbalanced": _n_unbalanced,
                        "no_position": _n_no_position,
                        "dead_code_refused": _n_refused})
    return result if result != candidate_text else None


def _try_alternation_collapse(
    unit, cand, sides: dict[str, str],
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """S27-extend (axum-0019): collapse side-ALTERNATIVES merged as concatenation.

    A one-line-per-side alternative conflict (current `.extract::<Self>()`,
    replayed `.extract::<Host>()`) resolved as BOTH lines concatenated — sim
    1.00, one extra call chained, 'prefix `item` is unknown' downstream.
    When the resolved region contains a side's block immediately followed
    by the OTHER side's block (the union, not a choice), emit two collapse
    candidates (drop each block) and let the caller's gate verify.
    """
    CHNL = chr(10)
    resolved = cand.resolved_text or ""
    if not resolved.strip() or unit.marker_span is None:
        return None
    cur = (sides.get("current") or "").strip(CHNL)
    rep = (sides.get("replayed") or "").strip(CHNL)
    if not cur.strip() or not rep.strip():
        return None
    # The unit's region is small; the whole side texts are file-sized — use
    # only the ALTERNATIVE fragments: the lines of each side that appear in
    # the resolved region but not in the other side.
    res_lines = [l for l in resolved.split(CHNL) if l.strip()]
    cur_only = [l for l in cur.split(CHNL)
                if l.strip() and l not in rep]
    rep_only = [l for l in rep.split(CHNL)
                if l.strip() and l not in cur]
    if not (1 <= len(cur_only) <= 4 and 1 <= len(rep_only) <= 4):
        return None  # not a small alternation
    def _contains_seq(hay: list[str], needle: list[str]) -> bool:
        n = len(needle)
        return any(hay[i:i + n] == needle for i in range(len(hay) - n + 1))
    if not (_contains_seq(res_lines, cur_only) and _contains_seq(res_lines, rep_only)):
        return None  # both alternatives not present as sequences
    # Emit the two collapses as candidate texts.
    out = []
    for keep, drop, side_name in ((cur_only, rep_only, "current"),
                                  (rep_only, cur_only, "replayed")):
        # remove the dropped sequence (first occurrence)
        n = len(drop)
        txt_lines = resolved.split(CHNL)
        for i in range(len(txt_lines) - n + 1):
            if [l for l in txt_lines[i:i + n]] == drop:
                txt_lines = txt_lines[:i] + txt_lines[i + n:]
                break
        out.append((side_name, CHNL.join(txt_lines)))
    results = []
    for side_name, text in out:
        if not text.strip() or text == resolved:
            continue
        results.append((side_name, text))
    if len(results) < 2:
        return None
    cands = []
    for side_name, text in results:
        c = cand.model_copy(update={
            "resolved_text": text,
            "candidate_id": cand.candidate_id + f":altcol-{side_name[:4]}",
            "prompt_version": "deterministic_alternation_collapse",
            # RR57-62's cosmetic rider: the rung stamped its sibling's
            # provenance (a copy-paste) — its own registered class now.
            "provenance": "deterministic_alternation_collapse",
            "explanation": (
                f"alternation collapse: kept the {side_name} side's "
                f"alternative (both were concatenated)"),
        })
        cands.append((unit, c))
    return cands

def _try_side_consistency_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
    file_sides: tuple[dict, str] | None = None,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """Repair model candidates by restoring dropped common lines and deleting
    invented lines, using the merge itself as a structural prior.

    A valid merge candidate should usually be explainable as: lines from base,
    lines from ours, lines from theirs, plus a small number of novel
    reconciliation lines. When the model drops a line common to both sides
    (e.g. a closing brace, a return statement, a function call) or invents a
    line not in any side, that's a structural defect this repair targets.

    Two repair actions:
    1. **Common-line restore:** lines present in BOTH current AND replayed
       (agreed by both sides) but missing from the spliced candidate. Reinsert
       near the error line.
    2. **Novel-line delete:** lines in the spliced candidate but not in ANY
       side (base/current/replayed). The model invented them. Delete near the
       error line.

    Every inserted line comes from base/current/replayed (provenance-backed).
    Each hypothesis is validated via ``_braces_balanced``.

    C/C++ only: the side-consistency heuristic is designed for the structural
    defect profile of C weak-model output (dropped braces, invented bridge
    lines). For Python/Rust, deleting "novel" lines can remove legitimate
    reconciliation code the model produced.

    Returns a replacement ``accepted`` list (same whole-file-unit pattern as
    the other deterministic repairs), or ``None`` to defer to the LLM.
    """
    from capybase.verification import _parse_cc_error_line

    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    unit, _old_cand = accepted[fault_idx]
    _lang = unit.language
    # Gate on C/C++: the side-consistency heuristic (novel-line delete,
    # common-line restore) is designed for the structural defect profile of
    # C weak-model output. For Python/Rust, deleting "novel" lines can
    # remove legitimate reconciliation code the model produced.
    if not is_c_family(_lang):
        return None

    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001
        return None

    # Parse the error line from the first failure (for targeting).
    error_line = None
    for f in failures:
        error_line = _parse_cc_error_line(getattr(f, "message", "") or "")
        if error_line is not None:
            break

    # Gather the side texts. For a whole-file unit, use the original file sides.
    # For a marker-block unit, use the unit's three sides.
    # RR40-35: membership is TERMINATOR-BLIND — stage blobs carry
    # \r\n while a model-synthesized splice carries LF, and the raw
    # compare read every side line as "not in any side" (the novel-
    # line delete then removed legitimate baseline statements).
    def _cells(s: str) -> set[str]:
        return {ln.rstrip("\r") for ln in (s or "").split("\n")}
    base_lines = _cells(unit.base.text or "")
    cur_lines = _cells(unit.current.text or "")
    rep_lines = _cells(unit.replayed.text or "")
    # S30-156a: THE FILE-LEVEL SIDES. The fragments are the conflict
    # block's three texts — on a whole-file buffer nearly every line
    # reads as "novel" and the delete action removed arbitrary
    # legitimate lines (duckdb-0143: a random statement at r0:55;
    # 0139: a function-signature head, directly causing the follow-on
    # uninitialized-reference error). When the caller supplies the
    # pristine FILE sides (from _true_stage_sides) they take
    # precedence whenever they cover strictly more lines than the
    # fragments — "novel" then means INVENTED, not merely outside
    # the fragment.
    if file_sides is not None:
        _fs, _fb = file_sides
        _fb_lines = _cells(_fb or "")
        _fc_lines = _cells(_fs.get("current") or "")
        _fr_lines = _cells(_fs.get("replayed") or "")
        if len(_fb_lines | _fc_lines | _fr_lines) > \
                len(base_lines | cur_lines | rep_lines):
            base_lines, cur_lines, rep_lines = (
                _fb_lines, _fc_lines, _fr_lines)
    all_side_lines = base_lines | cur_lines | rep_lines
    # Lines common to both sides (agreed edits).
    common_lines = cur_lines & rep_lines

    spliced_lines = spliced.split("\n")
    spliced_set = {ln.rstrip("\r") for ln in spliced_lines}

    repaired = None

    # 1. Common-line restore: lines both sides have but the candidate dropped.
    # Enhanced with LCS-based context matching: for each missing common line,
    # find the optimal re-insertion point by matching 2 lines of surrounding
    # context from the base, rather than blindly inserting at the error line.
    missing_common = sorted(l for l in common_lines
                            if l.strip() and l not in spliced_set)
    if missing_common:
        # RR40-35 (review): the restored line joins the SPLICE's own
        # convention — the side sets are \r-blind, so the line arrives
        # bare; a CRLF splice (majority of its terminated cells) gets the
        # \r back. And the context match compares \r-blind cells on both
        # grids (a CRLF base against any splice matched no context line
        # and placement silently fell back to the error line).
        _cells_t = spliced_lines[:-1] if spliced_lines[-1:] == [""] \
            else spliced_lines
        _splice_eol = "\r" if (
            sum(1 for l in _cells_t if l.endswith("\r")) * 2
            > len(_cells_t)) else ""
        _splice_bare = [l.rstrip("\r") for l in spliced_lines]
        for line in missing_common[:3]:  # try up to 3 missing lines
            # Find the best insertion point using 2-line context matching.
            # Look for the line in the base to get its surrounding context.
            base_text_lines = [
                l.rstrip("\r") for l in (unit.base.text or "").split("\n")]
            best_pos = _find_lcs_insertion_point(
                _splice_bare, line, base_text_lines, error_line
            )
            if best_pos is not None and 0 <= best_pos <= len(spliced_lines):
                # S30-156a: never restore a line whose twin (whitespace-
                # insensitive) or whose modified variant already sits in
                # the buffer — the restore would duplicate it.
                _stripped = {l.strip() for l in spliced_lines}
                if line.strip() in _stripped or _is_modification_duplicate(
                        line, base_lines, _stripped) or (
                        _restore_would_duplicate(
                            line, spliced_lines, _lang)):
                    continue
                trial = list(spliced_lines)
                trial.insert(best_pos, line + _splice_eol)
                candidate_text = "\n".join(trial)
                if _braces_balanced(candidate_text, _lang):
                    repaired = candidate_text
                    break

    # 2. Novel-line delete: lines in the candidate not in ANY side, near the error.
    if repaired is None and error_line:
        target_idx = error_line - 1
        window = range(max(0, target_idx - 3), min(len(spliced_lines), target_idx + 4))
        for i in window:
            line = spliced_lines[i]
            if line.strip() and line.rstrip("\r") not in all_side_lines:
                # This line is invented by the model. Try deleting it.
                trial = list(spliced_lines)
                del trial[i]
                candidate_text = "\n".join(trial)
                if _braces_balanced(candidate_text, _lang):
                    repaired = candidate_text
                    break

    if repaired is None:
        return None

    # Return as a whole-file unit (same pattern as brace/cc repair).
    wf_unit = unit.model_copy(update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id) or unit.unit_id) + ":sidefix",
        unit_id=unit.unit_id,
        model_name=getattr(_old_cand, "model_name", "deterministic") or "deterministic",
        resolved_text=repaired,
        prompt_version="deterministic_side_consistency_repair",
        provenance="deterministic_side_consistency_repair",
        self_reported_confidence=0.0,
        explanation="deterministic side-consistency repair (common-line restore or novel-line delete)",
    )
    return [(wf_unit, wf_cand)]

@dataclass(frozen=True)
class _StructuralSignature:
    """Shallow structural properties of a text span, after string/comment masking.

    Used by side-consensus repair: when both sides agree on a structural
    property but the candidate disagrees, that's a high-confidence repair signal.
    """
    brace_delta: int       # { count - } count
    paren_delta: int       # ( count - ) count
    bracket_delta: int     # [ count - ] count
    trailing_semicolons: int   # lines ending with ; (code lines only)
    trailing_backslashes: int  # lines ending with \ (macro continuations)
    line_count: int

def _structural_signature(text: str, lang: str | None = None) -> _StructuralSignature:
    """Compute the structural signature of ``text``.

    Masks strings/comments first (so delimiters inside them don't count), then
    counts delimiter deltas and terminal-token patterns. O(n) scan.
    """
    from capybase.verification import _mask_strings_and_comments
    masked = _mask_strings_and_comments(text, lang or "c")
    brace_d = 0
    paren_d = 0
    bracket_d = 0
    semis = 0
    backslashes = 0
    lines = masked.split("\n")
    for line in lines:
        stripped = line.rstrip()
        for ch in stripped:
            if ch == "{":
                brace_d += 1
            elif ch == "}":
                brace_d -= 1
            elif ch == "(":
                paren_d += 1
            elif ch == ")":
                paren_d -= 1
            elif ch == "[":
                bracket_d += 1
            elif ch == "]":
                bracket_d -= 1
        if stripped.endswith(";"):
            semis += 1
        if stripped.endswith("\\"):
            backslashes += 1
    return _StructuralSignature(
        brace_delta=brace_d, paren_delta=paren_d, bracket_delta=bracket_d,
        trailing_semicolons=semis, trailing_backslashes=backslashes,
        line_count=len(lines),
    )

def _try_side_consensus_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """Repair candidates using side-consensus structural evidence.

    When both ``current`` and ``replayed`` sides agree on a structural property
    (brace delta, trailing semicolons, macro continuations) but the candidate
    disagrees, that's a high-confidence repair signal. The consensus is a
    structural prior from the merge itself — not a guess.

    Repair hypotheses (each validated by ``_braces_balanced``):
    - Both sides have ``brace_delta = 0``, candidate has ``+1`` (one fewer
      ``}`` than ``{``) → candidate dropped a closing brace. Append ``}``.
    - Both sides have ``brace_delta = 0``, candidate has ``-1`` (one extra
      ``}``) → candidate has a stray closing brace. Remove ``}`` from end.
    - Both sides have N trailing semicolons, candidate has N-1 → the candidate
      dropped a ``;`` on a line where both sides have one.
    - Both sides have N trailing backslashes, candidate has N-1 → the candidate
      broke a macro continuation.

    Every inserted token is traceable to the side consensus (provenance-backed).
    C/C++ only: the consensus heuristic is designed for C structural defects.

    Returns a replacement ``accepted`` list, or ``None`` to defer to the LLM.
    """

    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    unit, _old_cand = accepted[fault_idx]
    _lang = unit.language
    if not is_c_family(_lang):
        return None

    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001
        return None

    # RR40-36: the consensus compares HUNK-level side signatures
    # against the CANDIDATE's signature — valid only when the hunk IS
    # the file (whole-file units). On a marker-span unit the sides are
    # 5-line fragments while the spliced buffer is the whole file: a
    # brace delta from anywhere else in the file (or an unmasked
    # string brace) read as the hunk's disagreement and the repair
    # deleted closing braces from the FILE END; the semicolon and
    # macro windows compared fragment indices against file indices and
    # were inoperative past the fragment's length. Marker-span units
    # decline (the other rungs and the LLM own them).
    if unit.marker_span is not None:
        return None

    cur_sig = _structural_signature(unit.current.text or "", _lang)
    rep_sig = _structural_signature(unit.replayed.text or "", _lang)
    cand_sig = _structural_signature(spliced, _lang)

    repaired = None
    reason = ""

    # Brace consensus: both sides agree on brace_delta, candidate disagrees.
    # brace_delta = opens - closes, so (cand - cur) > 0 means candidate has
    # fewer closing braces than the sides (append '}'); < 0 means extra '}'
    # (remove from the end).
    if cur_sig.brace_delta == rep_sig.brace_delta and cand_sig.brace_delta != cur_sig.brace_delta:
        delta_diff = cand_sig.brace_delta - cur_sig.brace_delta
        if delta_diff > 0:
            # Candidate has fewer closing braces than both sides → append }
            repaired = spliced.rstrip("\n") + "\n" + "}" * delta_diff
            reason = f"brace consensus: both sides have delta={cur_sig.brace_delta}, candidate has {cand_sig.brace_delta}; appended {delta_diff} '}}'"
        elif delta_diff < 0:
            # Candidate has extra closing braces → try removing from the end
            lines = spliced.split("\n")
            to_remove = abs(delta_diff)
            removed = 0
            for i in range(len(lines) - 1, -1, -1):
                if removed >= to_remove:
                    break
                if lines[i].strip() == "}":
                    del lines[i]
                    removed += 1
            if removed == to_remove:
                repaired = "\n".join(lines)
                reason = f"brace consensus: removed {removed} extra '}}'"

    # Semicolon consensus: both sides have N trailing semicolons, candidate has fewer.
    if repaired is None and cur_sig.trailing_semicolons == rep_sig.trailing_semicolons \
            and cand_sig.trailing_semicolons < cur_sig.trailing_semicolons:
        # Find the line in the candidate that's missing a semicolon where both
        # sides have one. Compare line-by-line (rough but catches the common case).
        cur_lines = (unit.current.text or "").split("\n")
        rep_lines = (unit.replayed.text or "").split("\n")
        cand_lines = spliced.split("\n")
        # For each candidate line, check if a corresponding side line ends with ;
        # but the candidate doesn't.
        for i, cline in enumerate(cand_lines):
            c_stripped = cline.rstrip()
            if c_stripped and not c_stripped.endswith(";"):
                # Check if any side line at a similar position ends with ;
                for side_lines in (cur_lines, rep_lines):
                    for j in range(max(0, i - 2), min(len(side_lines), i + 3)):
                        s_stripped = side_lines[j].rstrip()
                        # Same content except for the trailing semicolon?
                        if s_stripped.endswith(";") and s_stripped[:-1].rstrip() == c_stripped:
                            # the cell keeps its own \r (RR40-35's law)
                            cand_lines[i] = c_stripped + ";" + (
                                "\r" if cline.endswith("\r") else "")
                            candidate_text = "\n".join(cand_lines)
                            if _braces_balanced(candidate_text, _lang):
                                repaired = candidate_text
                                reason = f"semicolon consensus: line {i+1} missing ';' that both sides have"
                                break
                    if repaired:
                        break
                if repaired:
                    break

    # Macro continuation consensus: both sides have N trailing backslashes,
    # candidate has fewer → the candidate broke a multi-line macro.
    if repaired is None and cur_sig.trailing_backslashes == rep_sig.trailing_backslashes \
            and cand_sig.trailing_backslashes < cur_sig.trailing_backslashes:
        # Find the candidate line that should end with \ but doesn't.
        cand_lines = spliced.split("\n")
        cur_lines = (unit.current.text or "").split("\n")
        rep_lines = (unit.replayed.text or "").split("\n")
        for i, cline in enumerate(cand_lines):
            c_stripped = cline.rstrip()
            if c_stripped and not c_stripped.endswith("\\"):
                for side_lines in (cur_lines, rep_lines):
                    for j in range(max(0, i - 2), min(len(side_lines), i + 3)):
                        s_stripped = side_lines[j].rstrip()
                        if s_stripped.endswith("\\") and s_stripped[:-1].rstrip() == c_stripped:
                            cand_lines[i] = c_stripped + "\\" + (
                                "\r" if cline.endswith("\r") else "")
                            candidate_text = "\n".join(cand_lines)
                            if _braces_balanced(candidate_text, _lang):
                                repaired = candidate_text
                                reason = f"backslash consensus: line {i+1} missing macro continuation"
                                break
                    if repaired:
                        break
                if repaired:
                    break

    if repaired is None:
        return None
    if not _braces_balanced(repaired, _lang):
        return None

    wf_unit = unit.model_copy(update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id) or unit.unit_id) + ":consensus",
        unit_id=unit.unit_id,
        model_name=getattr(_old_cand, "model_name", "deterministic") or "deterministic",
        resolved_text=repaired,
        prompt_version="deterministic_side_consensus_repair",
        provenance="deterministic_side_consensus_repair",
        self_reported_confidence=0.0,
        explanation=f"deterministic side-consensus repair ({reason})",
    )
    return [(wf_unit, wf_cand)]

def _try_deterministic_prefix_dedup(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """Strip a duplicated enclosing wrapper from resolved_text at the splice
    junction.

    The marker span excludes the enclosing wrapper (e.g. ``use crate::{``
    before the span and ``};`` after). A correct resolved_text that re-includes
    the wrapper produces a doubled prefix after splicing:

        use crate::{                                      ← existing wrapper
        use crate::{error::*, ConnectionTrait, ...};      ← resolved (re-includes)
        };                                                ← existing close

    Rust reports "expected identifier, found keyword ``use``" — the cargo error
    signature of a prefix collision. This repair detects when the resolved_text
    redundantly re-states the wrapper that's already present outside the span,
    strips the redundant wrapper lines from the resolved_text, and returns the
    corrected accepted list.

    Conservative: only acts when the line immediately before (or after) the
    marker span shares a statement head with the resolved_text's first (or
    last) line, AND stripping produces a brace-balanced result.
    """
    from capybase.verification import _brace_imbalance_line

    # Engagement gate: the cargo error signatures of prefix collision.
    prefix_error_patterns = (
        "expected identifier, found keyword",
        "expected item after attributes",
        "expected one of",
    )
    has_prefix_error = any(
        any(p in (getattr(f, "message", "") or "").lower() for p in prefix_error_patterns)
        for f in failures
    )
    if not has_prefix_error:
        return None
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    unit, old_cand = accepted[fault_idx]
    if unit.marker_span is None:
        return None  # whole-file unit — no junction
    start, end = unit.marker_span
    orig_lines = original.split("\n")
    resolved_lines = (old_cand.resolved_text or "").split("\n")
    if not resolved_lines or not resolved_lines[0].strip():
        return None
    # The line immediately before the marker span in the original file.
    prefix_line = orig_lines[start - 1].strip() if start > 0 else ""
    # The line immediately after the marker span.
    suffix_line = orig_lines[end + 1].strip() if end + 1 < len(orig_lines) else ""
    res_first = resolved_lines[0].strip()
    res_last = resolved_lines[-1].strip()

    # Detect: the resolved_text's first line redundantly re-states the wrapper
    # line before the span (same statement head, one is a prefix of the other).
    strip_first = (
        prefix_line
        and _is_statement_line(prefix_line) and _is_statement_line(res_first)
        and _same_statement_head(prefix_line, res_first)
        and res_first.startswith(prefix_line)
    )
    # Symmetric: the resolved_text's last line redundantly re-states the wrapper
    # line after the span.
    # Symmetric: the resolved_text's last line redundantly re-states the wrapper
    # line after the span. Two cases: (a) both are statement lines with the same
    # head (e.g. two ``use`` lines), or (b) both are closing delimiters (``};``,
    # ``)``, etc.) — the paired close of an opening wrapper that strip_first
    # already detected. Closing delimiters aren't "statement lines" but they're
    # wrapper fragments that must be stripped in tandem with the opening.
    is_closing_delim = lambda s: s.strip() in ("};", ")", "]", "};", ">", "},")
    strip_last = (
        suffix_line
        and res_last != res_first  # don't double-strip a single-line resolution
        and (
            # Case (a): both statement lines with same head.
            (_is_statement_line(suffix_line) and _is_statement_line(res_last)
             and _same_statement_head(suffix_line, res_last)
             and res_last.endswith(suffix_line))
            # Case (b): both are bare closing delimiters (paired with strip_first).
            or (strip_first and is_closing_delim(suffix_line)
                and res_last.strip() == suffix_line)
        )
    )
    if not strip_first and not strip_last:
        return None
    # Strip the redundant wrapper lines from the resolved_text.
    new_resolved = old_cand.resolved_text or ""
    new_lines = new_resolved.split("\n")
    if strip_first:
        new_lines = new_lines[1:]
    if strip_last and new_lines:
        new_lines = new_lines[:-1]
    new_resolved = "\n".join(new_lines)
    # Back-project: replace the fault unit's resolved_text with the stripped
    # version, then re-splice to verify the result is brace-balanced.
    new_cand = old_cand.model_copy(update={
        "resolved_text": new_resolved,
        "provenance": (old_cand.provenance or "plain_llm") + "+prefix_dedup",
    })
    result = list(accepted)
    result[fault_idx] = (unit, new_cand)
    try:
        spliced = _resolved_buffer(original, result)
    except Exception:  # noqa: BLE001
        return None
    # Safety: the repaired splice must be brace-balanced.
    _lang = unit.language
    if _brace_imbalance_line(spliced, _lang) is not None:
        return None
    return result


def _try_decl_signature_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
    diag: "list[str] | None" = None,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """TRIAL-R46 IC20 (php-0051): align a stale declaration with its
    definition — the refactor split across its own decl/def.

    The shape: git auto-merged the refactor's DEFINITIONS to one side's
    new signatures as clean context while the conflicted DECLARATION
    region resolved to the other side's stale prototypes (R46-0051:
    deterministic delete_side kept current's ``const char *name``
    declarations beside replayed's auto-merged ``const zend_string *``
    definitions). gcc's answer names the seat exactly —
    ``error: conflicting types for 'foo'`` AT THE DEFINITION — and the
    definition is the truth (it is what the tree implements), so the
    repair rewrites the nearest earlier declaration from the
    definition's own signature prefix. One line, verbatim-side content,
    diagnostic-driven; the blockdedup that chased 0051 instead DELETED
    two live bodies and the case escalated.

    RR43-18/19/20/27 (RF-895) hardened the classification (see
    _decl_def_signature_repair's law text): the anchor must be a real
    definition in THIS file, the declaration candidate a real prototype
    at file scope on MASKED text, and the GNU split head resolved.
    ``diag`` (optional) receives the decline reason — the beam's
    tried-marking gates blockdedup on the engaged class (RR43-27).

    Returns the fault unit as a whole-file unit carrying the repaired
    buffer, or None (not the shape / nothing to do). Re-validated by the
    caller's rung gate like every deterministic rung.
    """
    if fault_idx < 0 or fault_idx >= len(accepted):
        if diag is not None:
            diag.append("no_fault_unit")
        return None
    unit, _old_cand = accepted[fault_idx]
    if not is_c_family(unit.language):
        if diag is not None:
            diag.append("not_c_family")
        return None
    msgs = "\n".join(getattr(f, "message", "") or "" for f in failures)
    if "conflicting types" not in msgs:
        if diag is not None:
            diag.append("not_conflict_class")
        return None
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        if diag is not None:
            diag.append("splice_failed")
        return None
    from capybase.verification import _decl_def_signature_repair
    _why: list[str] = []
    out = _decl_def_signature_repair(
        spliced, msgs, unit.language,
        path=getattr(unit, "path", None), decline=_why)
    if out is None:
        if diag is not None:
            diag.append(_why[0] if _why else "declined")
        return None
    new_text, info = out
    if new_text == spliced:
        return None
    wf_unit = unit.model_copy(
        update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id)
                      or unit.unit_id) + ":declsig",
        unit_id=unit.unit_id,
        model_name="deterministic",
        resolved_text=new_text,
        prompt_version="deterministic_decl_signature_repair",
        provenance="deterministic_decl_signature_repair",
        self_reported_confidence=0.0,
        explanation=(
            f"IC20 decl/def signature coherence: rewrote {info['symbol']}'s "
            f"declaration (line {info['decl_line']}) from its definition "
            f"(line {info['def_line']})"),
    )
    return [(wf_unit, wf_cand)]


def _parameter_coherence_decline_reason(
    failures: list,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
) -> str | None:
    """IC22: the decline reason for the journal (the house law — a
    silent decline is an unattributable band). Returns None when the
    rung SHOULD fire (the caller proceeds)."""
    msgs = "\n".join(getattr(f, "message", "") or "" for f in failures)
    # RR57-61: BOTH trigger classes — the member twin ('X' is not a
    # member of 'Y', 0121's second coherence error) is in-scope for
    # the try; the old journal-only check answered
    # not_the_not_declared_class for a class the try FIRES on, and a
    # real decline (sym-present, both-declare) journaled the wrong
    # band.
    m = (re.search(
        r"error:\s*['\"\u2018\u2019]?(\w+)['\"\u2018\u2019]?"
        r"\s+was not declared in this scope", msgs)
        or re.search(
        r"error:\s*['\"\u2018\u2019]?(\w+)['\"\u2018\u2019]?"
        r"\s+is not a member of", msgs))
    if not m:
        return "not_the_not_declared_class"
    sym = m.group(1)
    decl_re = re.compile(
        rf"\(\s*[^;{{}}]*\b\w+(?:\s+[&*]+|\s+)\**{sym}\b\s*(?:,|\))")
    hit = False
    for unit, cand in accepted:
        if unit.marker_span is None:
            continue
        cur_d = bool(decl_re.search(unit.current.text or ""))
        rep_d = bool(decl_re.search(unit.replayed.text or ""))
        if cur_d == rep_d:
            continue
        # RR56-06: word boundaries — the bare substring matched short
        # parameter names ('id' inside 'void'/'valid', 'n' inside
        # 'int'/'return') and falsely skipped the unit
        if re.search(rf"\b{re.escape(sym)}\b",
                     cand.resolved_text or ""):
            return f"symbol_present_in_resolved:{unit.unit_id}"
        hit = True
    return None if hit else "no_side_declares_the_symbol"


def _try_parameter_coherence_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """TRIAL-R48 IC22 (duckdb-0121): when a merge drops a side's
    function PARAMETER, surgically restore the declaring side's region.

    The shape: the conflict block IS the signature region; the body's
    uses of the parameter survived as git-merged context; the unit's
    resolution (a model merge, 0121's plain_llm) dropped the parameter
    and PASSED unit validation (the body sits outside the unit); the
    composed buffer fails ``'X' was not declared``; every repair seat
    correctly declines — symbol_inject cannot inject a parameter, and
    the whole-file side swaps take the ENTIRE file from one side
    (0121: current-only dies on IsEqu at 294, replayed-only on the
    parameter at 173 — only the human's WEAVE compiles). The surgical
    repair the swaps cannot express: find the ONE unit whose region
    declares X as a parameter in exactly ONE side's text, and splice
    THAT side's slice into that unit — every other unit keeps its own
    resolution. Diagnostic-driven (the compiler names X); the rung
    gate re-validates the composed buffer like every rung.
    """
    # NOTE: no fault_idx guard — the rung scans ALL units (the missing
    # symbol's declaring unit is often NOT the attributed fault unit;
    # 0121's replay: attribution read -1 while the declaring unit sat
    # one index away).
    msgs = "\n".join(getattr(f, "message", "") or "" for f in failures)
    m = (re.search(
        r"error:\s*['\"\u2018\u2019]?(\w+)['\"\u2018\u2019]?\s+was not declared in this scope",
        msgs)
        or re.search(
        # the member twin (the SECOND coherence error 0121's replay
        # exposed once the parameter was restored): 'X' is not a member
        # of 'Y' — a member the declaring side's slice carries.
        r"error:\s*['\"\u2018\u2019]?(\w+)['\"\u2018\u2019]?\s+is not a member of",
        msgs))
    if not m:
        return None
    sym = m.group(1)
    # A DECLARATION shape: `Type &X,` / `Type X)` (a parameter) or a
    # member definition `Ret X(...)` — a bare call-site mention must
    # not false-positive.
    decl_re = re.compile(
        rf"\(\s*[^;{{}}]*\b\w+(?:\s+[&*]+|\s+)\**{sym}\b\s*(?:,|\))"
        rf"|\b(?:static\s+)?[\w:<>&*\s]+\b{sym}\s*\(")
    changed = False
    out: list[tuple[ConflictUnit, CandidateResolution]] = []
    for unit, cand in accepted:
        if unit.marker_span is None or changed:
            out.append((unit, cand))
            continue
        cur = unit.current.text or ""
        rep = unit.replayed.text or ""
        cur_declares = bool(decl_re.search(cur))
        rep_declares = bool(decl_re.search(rep))
        if cur_declares == rep_declares:
            # absent in both (not this class) or in both (ambiguous —
            # the diagnostic needs a different fix)
            out.append((unit, cand))
            continue
        # RR56-06: word boundaries (the decline-reason twin's own law)
        if re.search(rf"\b{re.escape(sym)}\b",
                           cand.resolved_text or ""):
            out.append((unit, cand))
            continue
        side_text = cur if cur_declares else rep
        side_name = "current" if cur_declares else "replayed"
        new_cand = cand.model_copy(update={
            "candidate_id": (cand.candidate_id or unit.unit_id)
            + f":paramsig-{side_name}",
            "resolved_text": side_text,
            "model_name": "deterministic",
            "prompt_version": "deterministic_parameter_coherence",
            "provenance": "deterministic_parameter_coherence",
            "self_reported_confidence": 0.0,
            "explanation": (
                f"IC22 parameter coherence: '{sym}' is a parameter only "
                f"in the {side_name} side's signature for this region; "
                f"the merged text dropped it while the surrounding "
                f"context still uses it — restored the {side_name} "
                f"slice for this unit"),
        })
        out.append((unit, new_cand))
        changed = True
    return out if changed else None


# TRIAL-R57 IC-DECLDEF-MISMATCH (duckdb-0139, the token-grain
# forensics): the `no declaration matches` class. The marker span is
# the def's parameter TAIL; BOTH arms are dead against the header's
# declaration (current = 4-param `const`, replayed = 3-param no
# `const`, the declaration = 3-param `const`) — the compiling form is
# a CROSS-ARM SUB-LINE WEAVE (replayed's params + current's
# qualifier), which no arm-picking mechanism can express by
# construction and which the model missed at confidence 1.0 (it
# re-added the dropped parameter, the inverse of the truth). The
# declaration's authority is a fact of the tree: the header merged
# cleanly and the compiler enforces it.
_DECLDEF_MISMATCH_RE = re.compile(
    r"error:\s*no declaration matches"
    r"|error:\s*out-of-line definition of\s+'[^']*'"
    r"\s+does not match any declaration")
_ARM_SIG_TAIL_RE = re.compile(
    r"\)((?:\s*\b(?:const|noexcept|override|final)\b)*)\s*\{")


def _quoted_def_signature(msgs: str) -> "str | None":
    """The def signature the diagnostic quotes (gcc's `no declaration
    matches '<sig>'` — the curly-quoted form the local backends emit
    and the ASCII-quoted form alike)."""
    m = re.search(
        "no declaration matches\\s*[\\u2018\\u2019'\\\"]"
        "([^\\u2018\\u2019'\\\"\\n]+)"
        "[\\u2018\\u2019'\\\"]",
        msgs)
    if m is None:
        # RR57-41: the clang wording's fallback CAPTURES the name —
        # the old groupless pattern matched and .group(1) raised
        # IndexError out of the seat on exactly the class the rung
        # registers as in-scope. RR58-06: the CURLY-quoted form too
        # (the local backends' emission — the ASCII-only fallback
        # missed it and the method fell to the legacy first-tail).
        m = re.search(
            "out-of-line definition of\\s*[\u2018\u2019'\\\"]"
            "([^\u2018\u2019'\\\"\\n]+)[\u2018\u2019'\\\"]",
            msgs)
    return m.group(1).strip() if m else None


def _arm_sig_tail(arm_text: str):
    """(quals, match) for an arm carrying a signature-tail + opening
    brace — `)...quals {`. None when the arm has no such shape."""
    m = _ARM_SIG_TAIL_RE.search(arm_text)
    if m is None:
        return None
    return (m.group(1).strip(), m)


def _arm_sig_tail_for(arm_text: str, method: "str | None",
                      want_params: "str | None" = None):
    """RR57-43: the arm's signature tail BOUND to the diagnostic's
    method — the tail anchored at the method's own parameter span,
    never the arm's FIRST `)...{` (a multi-method arm's first tail
    belongs to the wrong method; the diagnostic names m2 while the
    first tail is m1's — the rung re-qualified m1 and swapped its
    body while the actual mismatch went untouched). A FRAGMENT arm
    (the 0139 shape — the marker span is the def's parameter TAIL,
    the method name absent) falls back to the legacy first-tail: the
    arm IS the named method's fragment. RR58-07: when the diagnostic
    quotes a PARAMETER SHAPE, only a span whose own parameters match
    (whitespace-normalized) binds — an overload-shaped arm with the
    same name but different params is the wrong method too."""
    if not method:
        return _arm_sig_tail(arm_text)  # no name to bind — legacy
    _found = False
    for mm in re.finditer(
            rf"\b{re.escape(method)}\s*\(", arm_text):
        _found = True
        ps = _paren_span(arm_text, mm.end() - 1)
        if ps is None:
            continue
        if want_params is not None and not _params_shape_match(
                want_params, arm_text[mm.end():ps[1] - 1]):
            continue  # RR58-07: overload shape mismatch
        m = _ARM_SIG_TAIL_RE.match(arm_text, ps[1] - 1)
        if m is not None:
            return (m.group(1).strip(), m)
    if not _found:
        return _arm_sig_tail(arm_text)  # a fragment arm — legacy
    return None


def _params_shape_match(want: str, got: str) -> bool:
    """RR58-07: does the span's parameter list carry the diagnostic's
    quoted shape? Token comparison (identifiers + ``&``/``*``) with
    the span side's trailing parameter NAME dropped — diagnostics
    quote types namelessly (``m(Matcher&)`` against the arm's
    ``Matcher &a``) while overloads differ in the TYPE tokens
    (``f(int)`` vs ``f(double)``)."""
    _ident = r"[A-Za-z_]\w*"

    def _toks(s: str):
        return re.findall(rf"{_ident}|[&*]", s)

    def _segs(s: str):
        return [x.strip() for x in s.split(",") if x.strip()]

    ws, gs = _segs(want), _segs(got)
    if len(ws) != len(gs):
        return False
    for w, g in zip(ws, gs):
        wt, gt = _toks(w), _toks(g)
        if len(gt) >= 2 and re.fullmatch(_ident, gt[-1]):
            gt = gt[:-1]  # drop the parameter NAME (types quote nameless)
        if wt != gt:
            return False
    return True


def _weave_method(msgs: str) -> "str | None":
    """RR57-43: the method name the mismatch diagnostic quotes — the
    weaver binds its tails to THIS name."""
    quoted = _quoted_def_signature(msgs)
    if not quoted:
        return None
    mq = re.search(r"([\w:]+)::(\w+)\s*\(", quoted)
    if mq is not None:
        return mq.group(2)
    # RR58-06: clang's quoted form 'G::method' (no parameter list —
    # the vocabulary RR57-41 made crash-free). Both param-requiring
    # patterns miss it; falling to the legacy first-tail here
    # re-qualified the WRONG method (RR57-43's disease, alive on
    # exactly this dialect). The last ::-segment is the method.
    mq = re.search(r"([\w:]+)::(\w+)\s*$", quoted.strip())
    if mq is not None:
        return mq.group(2)
    mq = re.match(r"\s*(\w+)\s*\(", quoted)
    return mq.group(1) if mq else None


def _weave_method_params(msgs: str) -> "str | None":
    """RR58-07: the parameter shape the diagnostic quotes (the text
    inside the quoted signature's parens, whitespace-normalized) —
    None when the wording carries no parameter list ('G::method')."""
    quoted = _quoted_def_signature(msgs)
    if not quoted:
        return None
    mq = re.search(
        r"[\w:]+\s*\(([^()]*(?:\([^()]*\)[^()]*)*)\)\s*$",
        quoted.strip())
    return _norm_ws(mq.group(1)) if mq is not None else None


def _norm_ws(t: str) -> str:
    return "".join(t.split())


def _signature_tail_weave_decline_reason(
    failures: list,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
) -> str | None:
    """The weaver half's journal vocabulary (the house law — a silent
    decline is an unattributable band). None when the rung fires."""
    msgs = "\n".join(getattr(f, "message", "") or "" for f in failures)
    if not _DECLDEF_MISMATCH_RE.search(msgs):
        return "not_the_mismatch_class"
    _method = _weave_method(msgs)
    _params = _weave_method_params(msgs)   # RR58-07: the quoted shape
    hits = 0
    for unit, cand in accepted:
        if unit.marker_span is None:
            continue
        cur, rep = unit.current.text or "", unit.replayed.text or ""
        ct, rt = (_arm_sig_tail_for(cur, _method, _params),
                  _arm_sig_tail_for(rep, _method, _params))
        if ct is None or rt is None:
            continue
        if ct[0] == rt[0]:
            continue  # identical qualifiers — nothing to weave
        if (_norm_ws(cand.resolved_text or "") != _norm_ws(cur)
                and _norm_ws(cand.resolved_text or "") != _norm_ws(rep)):
            continue  # the resolution is not an arm verbatim
        hits += 1
    if hits == 0:
        return "no_weavable_unit"
    if hits > 1:
        return "ambiguous_units"
    # RR57-45: the try's LAST decline leg, computed here too (the
    # single-source law) — a weave that reproduces the used arm
    # verbatim is a no-op and the try declines without firing.
    for unit, cand in accepted:
        if unit.marker_span is None:
            continue
        cur, rep = unit.current.text or "", unit.replayed.text or ""
        ct, rt = (_arm_sig_tail_for(cur, _method, _params),
                  _arm_sig_tail_for(rep, _method, _params))
        if ct is None or rt is None or ct[0] == rt[0]:
            continue
        res = _norm_ws(cand.resolved_text or "")
        if res not in (_norm_ws(cur), _norm_ws(rep)):
            continue
        used_quals = ct[0] if res == _norm_ws(cur) else rt[0]
        other_text = rep if res == _norm_ws(cur) else cur
        m_other = _arm_sig_tail_for(other_text, _method)
        if m_other is None:
            continue
        m_other = m_other[1]
        woven = (other_text[:m_other.start()]
                 + ")" + (f" {used_quals}" if used_quals else "") + " {"
                 + other_text[m_other.end():])
        if _norm_ws(woven) == res:
            return "woven_noop"
    return None


def _file_wide_rename_buffer(buf: str, sym: str, hint: str) -> "str | None":
    """TRIAL-R60 IC-DID-YOU-MEAN (duckdb-0083): the compiler's own
    `did you mean 'Node4'?` rename hint applied FILE-WIDE.

    The rename rung's first variant fixes the DIAGNOSTIC'S line alone;
    on 0083 that cleared one use of the era-retired `Node` and the
    re-gate failed on the next — the class is a whole-symbol era
    rename, and the hint is a free, compiler-verified rename map.
    Every word-boundary occurrence of ``sym`` becomes ``hint``; None
    when nothing changes (the caller's single-line variant already
    stood). The ladder's re-gate is the rail — a wrong rename fails
    validation and the buffer stands."""
    if not sym or not hint or sym == hint:
        return None
    out = re.sub(rf"\b{re.escape(sym)}\b", hint, buf)
    return out if out != buf else None


def _try_signature_tail_weave(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> "list[tuple[ConflictUnit, CandidateResolution]] | None":
    """IC-DECLDEF-MISMATCH, the WEAVE half (duckdb-0139): when the
    gate's diagnostic is a declaration mismatch and a unit's TWO ARMS
    each carry a signature tail whose QUALIFIERS differ, the compiling
    form is the OTHER arm's text wearing the used arm's qualifiers —
    the cross-arm sub-line weave no arm-picking mechanism can express
    (both arms are dead against the header's declaration by
    construction; the arms carry the matching BODY too — the used
    arm's params name the body's identifiers, so the other arm's body
    is the coherent one for its own params). The rung swaps the used
    arm's qualifier run onto the other arm verbatim; the ladder's
    re-gate is the rail (a wrong weave fails revalidation and the
    take stands). Diagnostic-driven; no model requests."""
    msgs = "\n".join(getattr(f, "message", "") or "" for f in failures)
    if not _DECLDEF_MISMATCH_RE.search(msgs):
        return None
    # RR57-42: the ambiguous_units conservative law is ENFORCED in
    # the try path, not just journaled — the old loop fired on the
    # FIRST weavable unit while the decline-reason seat said
    # "ambiguous" (two weavable units, the wrong one woven, the
    # per-signature tried-tag burned, the correct unit's weave never
    # attempted). Count the weavable hits first; >1 declines whole.
    # RR57-43: the tails are BOUND to the diagnostic's method —
    # never the arms' first `)...{` (a multi-method arm re-qualified
    # the wrong method while the actual mismatch went untouched).
    _method = _weave_method(msgs)
    _params = _weave_method_params(msgs)   # RR58-07: the quoted shape
    _weavable = 0
    for unit, cand in accepted:
        if unit.marker_span is None:
            continue
        cur, rep = unit.current.text or "", unit.replayed.text or ""
        if not cur.strip() or not rep.strip():
            continue
        ct, rt = (_arm_sig_tail_for(cur, _method, _params),
                  _arm_sig_tail_for(rep, _method, _params))
        if ct is None or rt is None or ct[0] == rt[0]:
            continue
        res = _norm_ws(cand.resolved_text or "")
        if res not in (_norm_ws(cur), _norm_ws(rep)):
            continue
        _weavable += 1
        if _weavable > 1:
            return None
    fired = False
    out: list[tuple[ConflictUnit, CandidateResolution]] = []
    for unit, cand in accepted:
        if unit.marker_span is None or fired:
            out.append((unit, cand))
            continue
        cur, rep = unit.current.text or "", unit.replayed.text or ""
        if not cur.strip() or not rep.strip():
            out.append((unit, cand))
            continue
        ct, rt = (_arm_sig_tail_for(cur, _method, _params),
                  _arm_sig_tail_for(rep, _method, _params))
        if ct is None or rt is None or ct[0] == rt[0]:
            out.append((unit, cand))
            continue
        res = _norm_ws(cand.resolved_text or "")
        if res not in (_norm_ws(cur), _norm_ws(rep)):
            out.append((unit, cand))
            continue
        used = "current" if res == _norm_ws(cur) else "replayed"
        used_quals = ct[0] if used == "current" else rt[0]
        other_text = rep if used == "current" else cur
        other_name = "replayed" if used == "current" else "current"
        m_other = _arm_sig_tail_for(other_text, _method)[1]
        woven = (other_text[:m_other.start()]
                 + ")" + (f" {used_quals}" if used_quals else "") + " {"
                 + other_text[m_other.end():])
        if _norm_ws(woven) == res:
            out.append((unit, cand))
            continue
        new_cand = cand.model_copy(update={
            "candidate_id": (cand.candidate_id or unit.unit_id)
            + f":sigtail-{other_name}",
            "resolved_text": woven,
            "model_name": "deterministic",
            "prompt_version": "deterministic_signature_tail_weave",
            "provenance": "deterministic_signature_tail_weave",
            "self_reported_confidence": 0.0,
            "explanation": (
                f"IC-DECLDEF-MISMATCH weave: both arms of this "
                f"signature tail are dead against the header's "
                f"declaration; spliced the {used} arm's qualifiers "
                f"('{used_quals or 'none'}') onto the {other_name} "
                f"arm's parameter list — the cross-arm form the "
                f"side-picking mechanisms cannot express"),
        })
        out.append((unit, new_cand))
        fired = True
    return out if fired else None


def _paren_span(text: str, open_idx: int) -> "tuple[int, int] | None":
    """(start, end) of the balanced (...) starting at open_idx (the
    index of '(' itself); end is the index AFTER the matching ')'."""
    depth = 0
    for i in range(open_idx, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return (open_idx, i + 1)
    return None


def _decldef_alignment_decline_reason(
    failures: list,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    read_file=None,
) -> str | None:
    """The alignment half's journal vocabulary. None when the rung
    fires."""
    msgs = "\n".join(getattr(f, "message", "") or "" for f in failures)
    if not _DECLDEF_MISMATCH_RE.search(msgs):
        return "not_the_mismatch_class"
    if _quoted_def_signature(msgs) is None:
        return "no_quoted_signature"
    if read_file is None:
        return "no_reader"
    return None


def _try_decldef_mismatch_repair(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
    read_file=None,
    decline: "list | None" = None,
) -> "list[tuple[ConflictUnit, CandidateResolution]] | None":
    """IC-DECLDEF-MISMATCH, the ALIGNMENT half (V2 after duckdb-0120):
    rewrite the buffer's failing DEFINITION to the DECLARATION the
    tree carries — the header merged cleanly and the compiler
    enforces its form (the diagnostic names the method; the
    same-stem declaration is the authority). The weaver half owns the
    class when the body references a dropped parameter (the arm swap
    carries the coherent body); this rung fires when the signature
    ALONE is wrong — the dropped-parameter guard declines into the
    weaver's territory instead of shipping a candidate the gate would
    refuse. V2 (TRIAL-R60): the header search covers the INCLUDE TREE
    (the shapes: same-dir, then the src/include/<sub> mirror of the
    conflict file's subtree; the recorded exception: the literal
    src/include/duckdb/<sub> — 0120's header lived in the include
    tree and the same-dir-only search silently declined), every
    internal decline NAMES itself through
    the ``decline`` out-param (the empty-reason bug: the rung fired
    and declined invisibly), and a header that declares NO such
    method drives the REMOVAL arm (the refactor removed it; the def
    follows it out; the re-gate is the rail). One rewrite or one
    removal, the re-gate is the rail."""
    msgs = "\n".join(getattr(f, "message", "") or "" for f in failures)
    quoted = _quoted_def_signature(msgs)
    if quoted is None:
        if decline is not None:
            decline.append("no_quoted_signature")
        return None
    mq = re.search(r"([\w:]+)::(\w+)\s*\(", quoted)
    if mq is None:
        if decline is not None:
            decline.append("no_method_in_signature")
        return None
    method = mq.group(2)
    try:
        buffer = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        # RR57-81: NAMED — never the empty-reason null.
        if decline is not None:
            decline.append("splice_failed")
        return None
    # RR57-43: the buffer anchor is CLASS-SCOPED before it is bare —
    # an earlier same-named overload (`process(double)` beside the
    # diagnostic's `process(int, int)`) won the old first-match and
    # burned the ONE rewrite the law allows on the wrong overload.
    # Full scope first, the trailing class segment second (an
    # intra-namespace def carries only the tail), bare name last.
    _cls_full = mq.group(1)
    _cls_tail = _cls_full.rsplit("::", 1)[-1]
    dm = None
    for _pat in (
            rf"{re.escape(_cls_full)}::{re.escape(method)}\s*\(",
            rf"{re.escape(_cls_tail)}::{re.escape(method)}\s*\(",
            rf"\b{re.escape(method)}\s*\("):
        dm = re.search(_pat, buffer)
        if dm is not None:
            break
    if dm is None:
        if decline is not None:
            decline.append("no_def_in_buffer")
        return None
    ps = _paren_span(buffer, dm.end() - 1)
    if ps is None:
        if decline is not None:
            decline.append("no_paren_span")
        return None
    after = buffer[ps[1]:]
    # IC-DECLDEF-V2: ctor member-initializer lists sit between the
    # params and the body (`) : helper(1) {`) — the opener allows one
    qm = re.match(
        r"\s*((?:\b(?:const|noexcept|override|final)\b\s*)*)"
        r"(?::([^{;}]*))?\{",
        after)
    if qm is None:
        # RR57-81: the def opener failed to parse (`auto f() -> int {`,
        # macros, first-anchor misses) — a NAMED decline, never the
        # empty-reason `reason: null` the window claimed to eliminate.
        if decline is not None:
            decline.append("no_body_opener")
        return None  # the def's opener doesn't open a body here
    def_params = buffer[ps[0] + 1:ps[1] - 1]
    def_quals = qm.group(1).strip()
    # the declaration: same-stem headers in the conflict file's dir
    unit = accepted[max(0, min(fault_idx, len(accepted) - 1))][0]
    d = (unit.path or "").rsplit("/", 1)
    stem = (d[1] if len(d) == 2 else d[0]).rsplit(".", 1)[0]
    base_dir = d[0] if len(d) == 2 else ""
    decl_params = decl_quals = None
    header_found = False
    method_in_header = None
    _overload_unlisted = False
    _params_for_match = buffer[ps[0] + 1:ps[1] - 1]
    # IC-DECLDEF-V2: the include-tree candidates (0120's header lived
    # at src/include/duckdb/parser/peg/ while the .cpp sits in
    # src/parser/peg/ — the same-dir-only search silently missed it).
    # The first two pairs are SHAPES, derived from the tree in hand
    # (the conflict file's own dir, then the src/include/ mirror of
    # its subtree); the duckdb pair is the RECORDED CASE's layout kept
    # as an exception — nothing derives the extra segment from the
    # repository being rebased, and it can only fire on a tree that
    # has that directory. It stands for the general shape of a root
    # outside src/include/ (`<top>/include/<sub>/` per top-level
    # directory), which needs a listing the rung's read_file hook does
    # not offer; generalize when a second repository wants such a root.
    _sub = (base_dir[len("src/"):] if base_dir.startswith("src/")
            else base_dir)
    _cands = [f"{base_dir}/{stem}.hpp", f"{base_dir}/{stem}.h"]
    if _sub:
        _cands += [f"src/include/{_sub}/{stem}.hpp",
                   f"src/include/{_sub}/{stem}.h",
                   # recorded-case layout, not a shape (see above)
                   f"src/include/duckdb/{_sub}/{stem}.hpp",
                   f"src/include/duckdb/{_sub}/{stem}.h"]
    if read_file is not None:
        for rel in _cands:
            try:
                htxt = read_file(rel).decode("utf-8", "replace")
            except Exception:  # noqa: BLE001 — absent/unreadable
                continue
            header_found = True
            method_in_header = False
            # RR57-43: the header scan is CLASS-SCOPED when the class
            # block is findable — a same-named method in an earlier
            # class's block won the old whole-file first-match and the
            # aligned-check compared the WRONG overload.
            _scan = htxt
            _cm = re.search(
                rf"\b(?:class|struct)\s+{re.escape(_cls_tail)}\b",
                htxt)
            if _cm is not None:
                _ce = htxt.find("};", _cm.end())
                if _ce != -1:
                    _scan = htxt[_cm.end():_ce]
            _decls = []
            for hm in re.finditer(
                    rf"\b{re.escape(method)}\s*\(", _scan):
                method_in_header = True
                # the indices are _scan-relative — every read stays
                # on _scan (an htxt read with a scan offset probed
                # past the class close and the removal arm fired)
                hp = _paren_span(_scan, hm.end() - 1)
                if hp is None:
                    continue
                htail = _scan[hp[1]:]
                hq = re.match(
                    r"\s*((?:\b(?:const|noexcept|override|final)\b\s*)*)"
                    r"\s*[;={]", htail)
                if hq is None:
                    continue
                _decls.append((_scan[hp[0] + 1:hp[1] - 1],
                               hq.group(1).strip()))
            # IC-DECLDEF-V2: OVERLOAD-shape matching — the header may
            # declare the NAME under a different overload (0120: the
            # PC-cache ctor while the diagnostic quotes the default);
            # align to the declaration whose parameter list matches
            # the def's, and only when NO overload matches is the
            # def's overload unlisted (the removal arm's territory)
            for _dp, _dq in _decls:
                if _norm_ws(_dp) == _norm_ws(_params_for_match):
                    decl_params, decl_quals = _dp, _dq
                    break
            if decl_params is None and _decls:
                _overload_unlisted = True
            elif _decls:
                break
    if decl_params is None:
        # IC-DECLDEF-V2 (duckdb-0120): a header WAS read but declares
        # no such method at all — the refactor REMOVED it (0120: the
        # topic dropped the default ctor from header AND def; the
        # merge carries the removal; our buffer kept the def). The
        # oracle's shape is the def's REMOVAL; the re-gate is the
        # rail. Only when a header was actually found (the same-stem
        # class) — an unreadable header tree declines honestly below.
        if header_found and (method_in_header is False
                             or _overload_unlisted):
            brace_open = ps[1] + qm.end() - 1  # index of '{'
            depth = 0
            end_i = None
            for i in range(brace_open, len(buffer)):
                if buffer[i] == "{":
                    depth += 1
                elif buffer[i] == "}":
                    depth -= 1
                    if depth == 0:
                        end_i = i
                        break
            if end_i is not None:
                line_start = buffer.rfind("\n", 0, dm.start()) + 1
                cut_end = end_i + 1
                if cut_end < len(buffer) and buffer[cut_end] == "\n":
                    cut_end += 1
                removed_def = buffer[:line_start] + buffer[cut_end:]
                if decline is not None:
                    decline.append("removed_undeclared_definition")
                wf_unit0 = unit.model_copy(
                    update={"marker_span": None,
                            "unit_kind": "whole_file"})
                wf_cand0 = CandidateResolution(
                    candidate_id=(unit.unit_id + ":decldef-removed"),
                    unit_id=unit.unit_id,
                    model_name="deterministic",
                    resolved_text=removed_def,
                    prompt_version="deterministic_decldef_alignment",
                    provenance="deterministic_decldef_alignment",
                    self_reported_confidence=0.0,
                    explanation=(
                        f"IC-DECLDEF-V2 removal: the header declares no "
                        f"{method} at all — the refactor removed it; the "
                        f"definition follows it out (the re-gate judges)"),
                )
                return [(wf_unit0, wf_cand0)]
        if decline is not None:
            decline.append("no_declaration_found")
        return None
    if (_norm_ws(decl_params) == _norm_ws(def_params)
            and _norm_ws(decl_quals) == _norm_ws(def_quals)):
        if decline is not None:
            decline.append("already_aligned")
        return None  # already aligned — the diagnostic is stale
    # the dropped-parameter guard: the weaver's class, not ours
    _names = lambda s: set(re.findall(r"\b[A-Za-z_]\w*\b", s))
    dropped = (_names(def_params) - _names(decl_params)) - {
        "const", "noexcept", "override", "final", "typename"}
    body_start = ps[1] + qm.end()
    # RR57-82: the probe covers the MEMBER-INITIALIZER LIST too — an
    # initializer that uses a def-only parameter (`) : helper(x) {`)
    # is as body-dependent as a body use.
    body_probe = buffer[ps[1]:body_start + 4000]
    if any(re.search(rf"\b{re.escape(n)}\b", body_probe)
           for n in dropped):
        if decline is not None:
            decline.append("body_uses_dropped_param")
        return None
    # RR57-82: the ctor's MEMBER-INITIALIZER LIST rides through the
    # rewrite — the old rebuild (params + quals + `{`) silently
    # ERASED the list, shipping semantics neither side carried (a
    # default-constructed member that may still compile). The quals
    # still align to the DECLARATION (the header's authority); the
    # init list comes from the def (declarations never carry one).
    _def_init = (qm.group(2) or "").strip()
    new_def = (buffer[:ps[0]]
               + f"({decl_params}) "
               + (f"{decl_quals} " if decl_quals else "")
               + (f": {_def_init} " if _def_init else "")
               + "{" + buffer[body_start:])
    wf_unit = unit.model_copy(
        update={"marker_span": None, "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(accepted[max(0, min(fault_idx,
                     len(accepted) - 1))][1], "candidate_id", unit.unit_id)
                      or unit.unit_id) + ":decldef",
        unit_id=unit.unit_id,
        model_name="deterministic",
        resolved_text=new_def,
        prompt_version="deterministic_decldef_alignment",
        provenance="deterministic_decldef_alignment",
        self_reported_confidence=0.0,
        explanation=(
            f"IC-DECLDEF-MISMATCH alignment: the header's declaration "
            f"is the authority the compiler enforces; rewrote "
            f"{method}'s definition to the declared parameter list"
            + (f" + '{decl_quals}'" if decl_quals else "")),
    )
    return [(wf_unit, wf_cand)]


def _is_nbsp_diagnostic(msg: str) -> bool:
    """True when a compiler diagnostic reports a stray U+00A0 non-breaking
    space — either C++'s ``extended character \\u00a0 is not valid in an
    identifier`` or GCC C-mode's octal UTF-8 bytes ``stray '\\302' in
    program`` / ``stray '\\240' in program`` (php-history-0028, 0076)."""
    if not msg:
        return False
    if "not valid in an identifier" in msg and (
        "\u00a0" in msg or "extended character" in msg
    ):
        return True
    return (
        "stray '\\302' in program" in msg
        or "stray '\\240' in program" in msg
    )


def _try_deterministic_unicode_ws_fold(
    failures: list,
    original: str,
    accepted: list[tuple[ConflictUnit, CandidateResolution]],
    fault_idx: int,
) -> list[tuple[ConflictUnit, CandidateResolution]] | None:
    """TRIAL-R81 (duckdb-0357): fold the model's nbsp-for-space artifact.

    The live case: the model's accepted merge carried U+00A0 inside an
    identifier context (``extended character \\u00a0 is not valid in an
    identifier``) — or in C mode as indentation (``stray '\\302' in
    program`` / ``stray '\\240' in program``) — while the character
    appeared in NO input text (base/current/replayed all clean), the
    classic LLM tokenization artifact of emitting a non-breaking space
    where a plain space belonged. The whole-file gate caught it
    correctly; every repair rung declined (``not_the_mismatch_class`` —
    the diagnostics name a character class no rung targets) and the case
    fell to the F1 takeover.

    THE FOLD: when the failure shape names the NBSP class, U+00A0 was
    absent from the original conflicted buffer, AND the spliced buffer
    actually carries U+00A0, replace U+00A0 with a plain space and hand
    the repaired buffer back for the ladder's own re-gate (``_accept_wf_
    deterministic_repair`` re-runs the build probe — a wrong fold
    declines there, the rung is safe by the ladder's contract, not by
    its own wit).
    """
    if fault_idx < 0 or fault_idx >= len(accepted):
        return None
    _shape = any(
        _is_nbsp_diagnostic(getattr(f, "message", "") or "")
        for f in failures
    )
    if not _shape:
        return None
    if "\u00a0" in (original or ""):
        return None
    try:
        spliced = _resolved_buffer(original, accepted)
    except Exception:  # noqa: BLE001 - splice may fail on bad spans
        return None
    if "\u00a0" not in spliced:
        return None
    repaired = spliced.replace("\u00a0", " ")
    if repaired == spliced:
        return None
    unit, _old_cand = accepted[fault_idx]
    wf_unit = unit.model_copy(update={"marker_span": None,
                                      "unit_kind": "whole_file"})
    wf_cand = CandidateResolution(
        candidate_id=(getattr(_old_cand, "candidate_id", unit.unit_id)
                      or unit.unit_id) + ":wsfold",
        unit_id=unit.unit_id,
        model_name=(getattr(_old_cand, "model_name", "deterministic")
                    or "deterministic"),
        resolved_text=repaired,
        prompt_version="deterministic_unicode_ws_fold",
        provenance="deterministic_unicode_ws_fold",
        self_reported_confidence=0.0,
        explanation=(
            "deterministic U+00A0→space fold (the model's nbsp-for-space "
            "tokenization artifact; the character is in no input text)"),
    )
    return [(wf_unit, wf_cand)]
