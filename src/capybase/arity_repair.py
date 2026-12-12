"""A call whose argument count a compiler diagnostic names, repaired surgically.

php-history-0028: a three-way merge left ONE auto-merged call site
(``reflection_property_get_effective_prop(ref, intern->ce, object)``,
outside both conflict blocks) carrying the arity of the branch that was
rebased away, while the upstream branch had changed the function to four
parameters. The build said so exactly — ``too few arguments to function
'...'; expected 4, have 3`` — and the one rung built for context-owned
failures, the context merge, asks the model to re-type the whole windowed
region (99 lines here) to change one of them. Measured: the model
reproduced 90 of the 99 lines byte-exactly, kept the broken call, and
reverted the weave inside the conflict region on the way.

This rung asks for LESS: it derives the broken call from the diagnostic
(the function name and the arity the compiler expects) and from the buffer
(every call to that function with its argument count, its definition, one
existing call with the expected count), and asks the model for ONLY the
broken statement. The reply is spliced by line range and the same
build gate judges; a declined rung leaves the buffer and the outcomes as
they were. Nothing here decides whether the candidate is right.

Derivation is sound on its inputs: the compiler names the function and
the arity; the scanner finds the calls; the definition line and an
arity-correct sibling come from the buffer. The candidate may be wrong —
the gate decides.
"""
from __future__ import annotations

import re
from pathlib import Path
from types import SimpleNamespace

from capybase.adapters.llm_openai import TRUNCATED_FINISH
from capybase.brace_utils import masked_lines
from capybase.diagnostic_text import _failure_summary

MECHANISM = "arity_repair"
APPLIED = "arity_repair_applied"
DECLINED = "arity_repair_declined"
PROVENANCE = "model_arity_repair"

# gcc/clang: too few|many arguments to function 'f'; expected N, have M
# rustc:   takes N arguments but M arguments were supplied
# (rustc's E0061 wording is also read by cross_unit._ARITY_ERROR_RE)
_ARITY_DIAG_RE = re.compile(
    r"(?:too (?:few|many) arguments to (?:function|macro)\s+"
    r"['\"\u2018`]([A-Za-z_]\w*)['\"\u2019`]\s*;?\s*expected\s+(\d+)\s*,\s*"
    r"(?:have|given)\s+(\d+))"
    r"|(?:['\"\u2018`]([A-Za-z_]\w*)['\"\u2019`]\s+takes\s+(\d+)\s+"
    r"arguments?\s+but\s+(\d+)\s+"
    r"(?:arguments?\s+w(?:as|ere)\s+supplied|supplied))",
    re.IGNORECASE,
)


def arity_diagnostic(failures: list) -> tuple[str, int, int, str] | None:
    """``(function, expected, supplied, message)`` for the first failure that
    names a call's argument count against a function's; None when none does.

    Inspects both ``f.message`` and any companion conflict-file errors stored
    in ``f.detail["all_real_errors"]``: gcc often reports an incompatible-
    pointer-type error before the ``too few arguments`` error on the same
    call line, and ``verify_file`` puts only the first line in ``message``.
    """
    candidates: list[str] = []
    for f in failures or ():
        msg = str(getattr(f, "message", f) or "")
        if msg:
            candidates.append(msg)
        detail = getattr(f, "detail", None)
        if isinstance(detail, dict):
            for extra in detail.get("all_real_errors") or ():
                s = str(extra or "")
                if s and s != msg:
                    candidates.append(s)
    for msg in candidates:
        m = _ARITY_DIAG_RE.search(msg)
        if not m:
            continue
        if m.group(1) is not None:
            name, exp, got = m.group(1), int(m.group(2)), int(m.group(3))
        else:
            name, exp, got = m.group(4), int(m.group(5)), int(m.group(6))
        if exp != got:
            return name, exp, got, msg
    return None


def _diag_line(message: str) -> int | None:
    """The 1-based line the diagnostic points at, read by the one
    error-line parser the rest of the code uses — gcc/clang's
    ``file:line:col: error:`` shape, and rustc's ``--> path:line:col``
    arrow, which is the wording ``_ARITY_DIAG_RE`` parses but which a
    gcc-only regex could never see."""
    from capybase.verification import _parse_cc_error_line
    return _parse_cc_error_line(message)


def _statement_extent(lines: list[str], start: int,
                      language: str | None = None,
                      limit: int = 8) -> tuple[int, int]:
    """``(first, last)`` 0-based inclusive line range of the statement that
    contains the call opening on line ``start``: from the start of the
    statement (the line, or the one after the previous ``;``/``}`` when the
    call spans lines) through the line that closes the call's parentheses
    and ends the statement."""
    # brace_utils's law: count on the masked lines — a comment's stray
    # `)` would close the call early and land the splice in the wrong
    # range; masked indices align with the raw lines one-for-one.
    masked = masked_lines("\n".join(lines), language)
    # locate the call's opening paren on `start`
    line = masked[start]
    open_pos = None
    for i, ch in enumerate(line):
        if ch == "(":
            open_pos = i
            break
    if open_pos is None:
        return start, start
    # walk forward counting parens from open_pos to find the closing line
    depth = 0
    last = start
    for j in range(start, min(len(lines), start + limit)):
        seg = masked[j][open_pos:] if j == start else masked[j]
        depth += seg.count("(") - seg.count(")")
        if depth <= 0:
            last = j
            break
        last = j
    # the statement may continue past the closing paren (a cast, `);`), but
    # must never cross a block-opening `{` into the next statement
    while (last + 1 < min(len(lines), start + limit)
           and ";" not in masked[last]
           and not masked[last].rstrip().endswith("{")):
        last += 1
    return start, last


def broken_call(buffer: str, name: str, expected: int, supplied: int,
                diag_line: int | None,
                language: str | None = None) -> dict | None:
    """The one call to ``name`` in ``buffer`` whose argument count is the
    diagnostic's ``supplied``, with its statement's line range. None when
    no call matches, or when several do and the diagnostic names none of
    them (the rung never guesses which call the compiler meant)."""
    from capybase.cross_unit import _scan_free_calls
    lines = buffer.split("\n")
    hits = [(n, a, ln) for n, a, ln in _scan_free_calls(buffer)
            if n == name and a == supplied]
    if not hits:
        return None
    if diag_line is not None:
        near = [h for h in hits if abs(h[2] + 1 - diag_line) <= 3]
        if near:
            hits = near
    if len(hits) > 1:
        # one statement can hold the same call twice, or a macro invoke it:
        # accept only when every hit sits inside one statement
        extents = {_statement_extent(lines, h[2], language) for h in hits}
        if len(extents) != 1:
            return None
    _n, _a, ln = hits[0]
    first, last = _statement_extent(lines, ln, language)
    return {
        "name": name, "expected": expected, "supplied": supplied,
        "call_line": ln, "first": first, "last": last,
        "statement": "\n".join(lines[first:last + 1]),
    }


_DEF_NON_TYPE_FIRST = frozenset({
    "return", "if", "else", "while", "for", "switch", "case", "goto",
    "sizeof", "typeof", "assert", "match", "yield", "await",
})


def _definition_block(lines: list[str], name: str,
                      language: str | None = None) -> tuple[str, int] | None:
    """The function's definition head in ``lines`` (the line through the
    closing of its parameter list), with its 0-based first line.

    Requires a declaration/return-type prefix before ``name(`` (or a type
    line immediately above a column-0 ``name(``) so a plain call site in a
    buffer with no definition is never mislabelled as the definition."""
    same_line_pat = re.compile(
        rf"^[ \t]*([A-Za-z_][\w \t*:<>]*?[\s*]+){re.escape(name)}[ \t]*\("
    )
    col0_pat = re.compile(rf"^{re.escape(name)}[ \t]*\(")
    # the parameter-list walk counts on the masked lines (brace_utils's
    # law): a comment's stray `)` would close a list still open
    masked = masked_lines("\n".join(lines), language)
    for i, ln in enumerate(lines):
        head_start = i
        m = same_line_pat.match(ln)
        if m:
            prefix = m.group(1).strip()
            if not prefix or any(ch in prefix for ch in "=(,?+-/!|&"):
                continue
            first_tok = prefix.split()[0].lstrip("*")
            if first_tok in _DEF_NON_TYPE_FIRST:
                continue
        elif col0_pat.match(ln) and i > 0:
            prev = lines[i - 1].strip()
            if (not prev or prev.endswith((";", "{", "}", ",", ")"))
                    or prev.startswith(("#", "//", "/*", "*"))
                    or any(ch in prev for ch in "=(,")):
                continue
            first_tok = prev.split()[0].lstrip("*")
            if first_tok in _DEF_NON_TYPE_FIRST:
                continue
            head_start = i - 1
        else:
            continue
        end = i
        depth = 0
        for j in range(i, min(len(lines), i + 8)):
            end = j
            depth += masked[j].count("(") - masked[j].count(")")
            if depth <= 0:
                break
        return "\n".join(lines[head_start:end + 1]), i
    return None


def _sibling_call(lines: list[str], name: str, expected: int,
                  skip: tuple[int, int],
                  language: str | None = None) -> tuple[str, int] | None:
    """One existing call to ``name`` with ``expected`` arguments, outside
    ``skip``, as a line block with its 0-based first line."""
    from capybase.cross_unit import _scan_free_calls
    definition = _definition_block(lines, name, language)
    # the paren walk and the terminator test read the masked lines
    # (brace_utils's law); the block text is spliced from the raw lines
    masked = masked_lines("\n".join(lines), language)
    for n, a, ln in _scan_free_calls("\n".join(lines)):
        if n != name or a != expected:
            continue
        if skip[0] <= ln <= skip[1]:
            continue
        # the definition's own head is `name(params)` too — not a call
        if definition is not None and definition[1] == ln:
            continue
        end = ln
        depth = 0
        seg_start = masked[ln].find(name)
        for j in range(ln, min(len(lines), ln + 6)):
            seg = masked[j][seg_start:] if j == ln else masked[j]
            depth += seg.count("(") - seg.count(")")
            end = j
            if depth <= 0:
                break
        while end + 1 < min(len(lines), ln + 8) and ";" not in masked[end]:
            end += 1
        return "\n".join(lines[ln:end + 1]), ln
    return None


def _fence(text: str, lang: str) -> str:
    return f"```{lang}\n{text}\n```"


def surgical_prompt(path: str, lang: str, lines: list[str], call: dict,
                    definition: str | None, definition_line: int | None,
                    sibling: str | None, sibling_line: int | None,
                    message: str, context_k: int = 12) -> str:
    """The ask: the diagnostic, the definition, one correct sibling call, the
    broken statement in bounded context — and ONLY that statement back."""
    first, last = call["first"], call["last"]
    ctx = "\n".join(lines[max(0, first - context_k):min(len(lines), last + 1 + context_k)])
    parts = [
        f"In `{path}` a three-way merge left ONE call with the wrong number of "
        "arguments. The build says:\n\n"
        f"    {message}\n",
    ]
    if definition is not None:
        parts.append(
            f"The function's definition (line {definition_line + 1}):\n"
            + _fence(definition, lang) + "\n")
    if sibling is not None:
        parts.append(
            f"An existing call with the right number of arguments (line "
            f"{sibling_line + 1}):\n" + _fence(sibling, lang) + "\n")
    parts.append(
        f"The broken call is the statement at line {first + 1}"
        f"{'-' + str(last + 1) if last != first else ''}:\n"
        + _fence(call["statement"], lang) + "\n")
    parts.append(
        f"The code around it (lines {max(0, first - context_k) + 1}-"
        f"{min(len(lines), last + 1 + context_k)}):\n"
        + _fence(ctx, lang) + "\n")
    parts.append(
        "Rewrite ONLY that statement so the call passes the arguments the "
        "definition takes, using the variables in scope at that call site. "
        "Keep the statement's type, assignment target and indentation "
        "exactly; write the statement on as many lines as it needs. Do not "
        "touch any other line.\n\n"
        'Respond with ONLY a JSON object: {"replacement": "<the corrected statement>"}')
    return "\n".join(parts)


def parse_replacement(raw: str) -> str | None:
    """The corrected statement from ``{"replacement": "..."}``; None when the
    reply is not that shape, is empty, or carries conflict markers or an
    elision placeholder (the model summarising instead of writing)."""
    from capybase.adapters.parsers import is_marker_line, parse_micro_json
    try:
        obj = parse_micro_json((raw or "").strip())
    except Exception:  # noqa: BLE001 — an unparseable reply declines
        return None
    rep = (obj or {}).get("replacement") if isinstance(obj, dict) else None
    if not isinstance(rep, str) or not rep.strip():
        return None
    if any(is_marker_line(ln) for ln in rep.splitlines()):
        return None
    if any(ln.strip() in ("...", "\u2026") for ln in rep.splitlines()):
        return None
    return rep


def _indent_of(line: str) -> str:
    return line[:len(line) - len(line.lstrip())]


def _repair_lines(call: dict, replacement: str, lines: list[str]) -> list[str]:
    """The statement's replacement lines, re-indented to the original
    statement's first-line indentation (the reply is bare)."""
    rep_lines = replacement.strip("\n").split("\n")
    base = _indent_of(lines[call["first"]])
    if rep_lines and not rep_lines[0][:1].isspace():
        rep_lines[0] = base + rep_lines[0]
    out = [ln.rstrip() for ln in rep_lines]
    if (lines[call["last"]].rstrip().endswith(";")
            and not out[-1].rstrip().endswith(";")):
        out[-1] = out[-1].rstrip() + ";"
    return out


def try_arity_repair(orch, path, language, original, units, accepted, buffer,
                     file_validation, composed_ranges,
                     wall_deadline=None) -> tuple | None:
    """The rung. ``([(unit, cand)], merged_buffer)`` when the corrected call
    passes the whole-file gate, else None (journaled). Never raises.
    ``wall_deadline`` (the file's wall, threaded from the wrapper) gates
    every prompt/reply leg's opening, not just the entry door."""
    def _wall_spent() -> bool:
        return (wall_deadline is not None
                and orch._wall_active_now() >= wall_deadline)
    def _decline(stage, reason, **extra):
        try:
            orch.journal.emit(
                DECLINED, {"path": path, "stage": stage, "reason": reason, **extra},
                step_index=orch.step, path=path)
        except Exception:  # noqa: BLE001 — the journal never breaks the rung
            pass

    try:
        failures = list(
            getattr(file_validation, "hard_failures", None) or [])
        diag = arity_diagnostic(failures)
        if diag is None:
            _decline("entry", "no_arity_diagnostic")
            return None
        name, expected, supplied, message = diag
        if not (buffer or "").strip():
            _decline("entry", "no_buffer")
            return None
        # the diagnostic must point OUTSIDE every unit's composed range: a
        # call inside a conflict region belongs to that unit's re-resolve
        dline = _diag_line(message)
        if dline is not None and composed_ranges and any(
                s + 1 <= dline <= e + 1 for s, e, *_ in composed_ranges):
            _decline("entry", "failure_inside_unit", line=dline)
            return None
        call = broken_call(buffer, name, expected, supplied, dline, language)
        if call is None:
            _decline("derive", "no_unique_broken_call",
                     function=name, expected=expected, supplied=supplied)
            return None
        lines = buffer.split("\n")
        definition = _definition_block(lines, name, language)
        sibling = _sibling_call(lines, name, expected,
                                (call["first"], call["last"]), language)
        prompt = surgical_prompt(
            path, language or "", lines, call,
            definition[0] if definition else None,
            definition[1] if definition else None,
            sibling[0] if sibling else None,
            sibling[1] if sibling else None,
            message)
        engine = orch.resolution_engine
        cfg = getattr(engine, "config", None)
        window = int(getattr(cfg, "context_window", 0) or 0) or 8192
        from capybase.conflict_model import estimate_tokens
        from capybase.orchestrator import round_complete
        _ar_key = (getattr(accepted[0][0], "unit_id", "")
                   if accepted else "") or path
        prompt_tok = estimate_tokens(prompt)
        out_tok = 1024
        if prompt_tok + out_tok > window - 256:
            _decline("prompt", "prompt_over_window",
                     prompt_tokens=prompt_tok, window=window)
            return None
        model_max = int(getattr(cfg, "max_tokens", 0) or 0) or 2048
        ask = max(256, min(window - prompt_tok, max(out_tok, model_max)))
        # The local endpoint bills hidden reasoning against the completion
        # budget: the same prompt returns a full reply on one draw and
        # nothing (finish_reason=length, zero content) on the next. One
        # bounded re-ask; the gate judges whatever comes back.
        replacement, finish, raw, asks = None, "", "", 0
        for _attempt in (1, 2):
            if _attempt == 2 and _wall_spent():
                # the re-ask is a prompt/reply leg like the first: the
                # entry door cleared the wall, the first leg (and its
                # build) may have spent past it
                _decline("reply", "wall_deadline_exhausted", asks=asks)
                return None
            resp = round_complete(orch, prompt, key=_ar_key, attempt=0,
                                  json_mode=True, max_tokens=ask)
            asks += 1
            finish = str(getattr(resp, "finish_reason", "") or "").lower()
            raw = resp.text if hasattr(resp, "text") else str(resp)
            if finish not in TRUNCATED_FINISH:
                replacement = parse_replacement(raw)
                if replacement is not None:
                    break
        if replacement is None:
            _decline("reply", "reply_truncated" if finish in TRUNCATED_FINISH
                     else "unparseable_replacement",
                     finish_reason=finish or None, reply_head=raw[:300],
                     asks=asks)
            return None
        from capybase.adapters.parsers import normalize_model_nbsp
        replacement = normalize_model_nbsp(replacement, buffer or "")
        new_lines = _repair_lines(call, replacement, lines)
        merged_lines = (lines[:call["first"]] + new_lines + lines[call["last"] + 1:])
        merged = "\n".join(merged_lines)
        if merged.strip() == (buffer or "").strip():
            _decline("splice", "no_op_replacement")
            return None
        target = Path(str(orch.git.repo)) / path
        # The pre-rung bytes the finally below puts back. An absent file is
        # one case: nothing is snapshotted and the gate's candidate is
        # removed again. Any other read error raises, to the rung's own
        # decline: nothing could be restored after a candidate went
        # through the gate.
        try:
            snapshot: bytes | None = target.read_bytes()
        except FileNotFoundError:
            snapshot = None

        def _verify_buf(buf: str):
            target.write_bytes(buf.encode("utf-8", "surrogateescape"))
            try:
                return orch.verification.verify_file(
                    path, language, original or "", [],
                    repo_root=str(orch.git.repo), whole_text=buf)
            except Exception as exc:  # noqa: BLE001 — a failed gate declines
                return SimpleNamespace(
                    passed=False,
                    hard_failures=[f"{type(exc).__name__}: {exc}"],
                    resolved_text=None)

        retried = False
        retry_finish = ""
        retry_head = ""
        try:
            check = _verify_buf(merged)
            if not check.passed:
                if _wall_spent():
                    # the compiler-feedback re-ask is a prompt/reply leg
                    # too: the verify build may have spent past the wall
                    # the entry door cleared
                    _decline("verify", "wall_deadline_exhausted", asks=asks)
                    return None
                err1 = _failure_summary(check)
                retry_prompt = (
                    f"{prompt}\n\n"
                    f"Your previous replacement:\n"
                    f"```{language or ''}\n" + "\n".join(new_lines) + "\n```\n\n"
                    f"Failed verification/build with:\n"
                    f"```\n{err1 or 'verify failed'}\n```\n"
                    f"Fix the error and return ONLY the JSON object with the "
                    f"corrected `replacement` string."
                )
                retry_tok = estimate_tokens(retry_prompt)
                if retry_tok + out_tok <= window - 256:
                    retry_ask = max(
                        256, min(window - retry_tok, max(out_tok, model_max)))
                    try:
                        resp2 = round_complete(
                            orch, retry_prompt, key=_ar_key, attempt=1,
                            json_mode=True, max_tokens=retry_ask)
                        asks += 1
                        retry_finish = str(
                            getattr(resp2, "finish_reason", "") or "").lower()
                        raw2 = resp2.text if hasattr(resp2, "text") else str(resp2)
                        retry_head = raw2[:200]
                    except Exception:  # noqa: BLE001 — fall through to attempt 1
                        retry_finish, raw2 = "", ""
                    replacement2 = (
                        parse_replacement(raw2)
                        if raw2 and retry_finish not in TRUNCATED_FINISH else None
                    )
                    if replacement2 is not None:
                        replacement2 = normalize_model_nbsp(replacement2, buffer or "")
                        new_lines2 = _repair_lines(call, replacement2, lines)
                        merged2 = "\n".join(
                            lines[:call["first"]] + new_lines2
                            + lines[call["last"] + 1:])
                        if (merged2.strip() != merged.strip()
                                and merged2.strip() != (buffer or "").strip()):
                            retried = True
                            check2 = _verify_buf(merged2)
                            check, new_lines, merged = (
                                check2, new_lines2, merged2)
            if not check.passed:
                extra = {"asks": asks, "retried": retried}
                if retry_finish:
                    extra["retry_finish"] = retry_finish
                if not retried and retry_head:
                    extra["retry_head"] = retry_head
                _decline(
                    "verify",
                    str((getattr(check, "hard_failures", None) or [""])[0]
                        or "verify failed")[:160],
                    replacement="\n".join(new_lines)[:400],
                    **extra)
                return None
        finally:
            if snapshot is not None:
                target.write_bytes(snapshot)
            else:
                # absent before the rung: the gate's candidate leaves with it
                target.unlink(missing_ok=True)
        validated = getattr(check, "resolved_text", None)
        final_merged = (
            validated if isinstance(validated, str) and validated else merged
        )
        unit = units[0].model_copy(update={
            "unit_id": f"{path}:arity_repair",
            "unit_kind": "whole_file",
            "marker_span": None,
        })
        cand = _candidate(unit, path, final_merged)
        try:
            orch.journal.emit(
                APPLIED,
                {"path": path, "function": name, "expected": expected,
                 "supplied": supplied, "line": call["first"] + 1,
                 "replacement": "\n".join(new_lines)[:400],
                 "bytes": len(final_merged), "asks": asks, "retried": retried},
                step_index=orch.step, path=path)
        except Exception:  # noqa: BLE001
            pass
        return [(unit, cand)], final_merged
    except Exception as exc:  # noqa: BLE001 — the rung never breaks escalation
        _decline("error", f"{type(exc).__name__}: {exc}"[:160])
        return None


def _candidate(unit, path: str, merged: str):
    from capybase.conflict_model import CandidateResolution
    return CandidateResolution(
        candidate_id=f"{path}:arity_repair",
        unit_id=unit.unit_id,
        model_name="arity_repair",
        resolved_text=merged,
        prompt_version="arity_repair_v1",
        provenance=PROVENANCE,
        self_reported_confidence=0.0,
        explanation=(
            "a compiler diagnostic named a call's argument count against its "
            "function's; one model ask rewrote only that statement, "
            "whole-file verified"),
    )
