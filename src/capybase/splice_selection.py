"""S28-139: ordered splice selection — block-capture generalized from a
binary decision to an ordered splice.

For conflicts whose sides are ADDITIVE (both sides contribute blocks; the open
question is their ORDER, not their content), the model returns a tiny
selection/order answer over the existing blocks and capybase materializes the
result verbatim from the conflict sides. Copied code is byte-identical by
construction; the answer costs tens of tokens instead of a full regeneration.

The gate (fitness in the SBCR ambiguity band) lives in the orchestrator; this
module is the pure protocol: decomposition, prompt, strict parse, and
materialization. Any protocol violation latches the unit to normal generation
(the S28-136 factoring latch pattern).
"""

from __future__ import annotations

import json
from typing import Any

PROMPT_SPLICE_SELECTION = "PROMPT_SPLICE#v1"

_CURRENT_TAG = "A"
_REPLAYED_TAG = "R"

# Strict answer shape: {"order": ["A1", "R1", ...], "glue": [{"after": "A1",
# "lines": ["..."]}]} — "after" may also be "start" (before everything) or
# "end" (after everything).
_ORDER_KEY = "order"
_GLUE_KEY = "glue"
_MAX_GLUE_INSERTIONS = 4
_MAX_GLUE_LINES = 3
_MAX_GLUE_LINE_CHARS = 120


def decompose_chunks(
    current_text: str, replayed_text: str, *, max_chunks: int = 16,
) -> list[dict[str, Any]] | None:
    """Split each conflict side into blocks: maximal runs of consecutive
    non-blank lines, numbered A1..An (current) and R1..Rm (replayed) in
    document order. Blank separators between same-side blocks are recorded so
    the materializer can restore them. Returns None when the shape doesn't
    fit the protocol (no blocks, or more than ``max_chunks`` total — too
    fragmented to order reliably).
    """
    chunks: list[dict[str, Any]] = []

    def _side(tag: str, text: str) -> int:
        lines = (text or "").split("\n")
        # Strip leading/trailing blanks of the conflict region.
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        n = 0
        run: list[str] = []
        blanks_before = 0
        for line in lines + ["\n"]:  # sentinel flushes the last run
            if line.strip():
                run.append(line)
            else:
                if run:
                    n += 1
                    chunks.append({
                        "id": f"{tag}{n}",
                        "side": "current" if tag == _CURRENT_TAG else "replayed",
                        "index": n,
                        "lines": list(run),
                        "blanks_before": blanks_before,
                    })
                    run = []
                    blanks_before = 1
                else:
                    blanks_before += 1
        return n

    na = _side(_CURRENT_TAG, current_text)
    nr = _side(_REPLAYED_TAG, replayed_text)
    if na == 0 or nr == 0:
        return None  # not an additive shape
    if na + nr > max_chunks:
        return None  # too fragmented
    return chunks


def _redact_preview(first: str) -> str:
    """S30-119b: THE PER-LINE BELT — a preview embedding a wrap
    delimiter (or a conflict marker, the sibling block's law)
    would close its sealed section early; the preview is DATA,
    redacted to the named placeholder. The chunk still
    participates in the splice: its ID is tool-minted, and the
    tool inserts the block verbatim — the preview is only a
    hint. The predicate is THE ONE source (S30-120)."""
    from capybase.model_probes import embeds_wrap_control
    if embeds_wrap_control(first):
        return "(preview redacted: embeds a control marker)"
    return first


def render_chunk_list(chunks: list[dict[str, Any]]) -> str:
    """Compact identities for the prompt: id, line count, first line verbatim."""
    lines: list[str] = []
    for c in chunks:
        first = _redact_preview(c["lines"][0].strip())
        if len(first) > 90:
            first = first[:87] + "..."
        extra = f" (+{len(c['lines']) - 1} more lines)" if len(c["lines"]) > 1 else ""
        lines.append(f'  {c["id"]}: {first}{extra}')
    return "\n".join(lines)


def build_splice_prompt(
    current_label: str,
    replayed_label: str,
    chunks: list[dict[str, Any]],
    *,
    max_glue_insertions: int = _MAX_GLUE_INSERTIONS,
    max_glue_lines: int = _MAX_GLUE_LINES,
) -> str:
    """The ordered-splice prompt: block identities + the strict answer
    contract. The model never regenerates block content — it orders it.
    The glue caps stated here are the SAME parameters the strict parse
    enforces: a prompt advertising caps the parse does not honour makes
    a legal-looking answer protocol-fail and latches the unit out of
    the mechanism. S30-119b: the block previews are REPO-DERIVED first
    lines — each section rides inside the untrusted-source wrap (the
    P72 doctrine), with the per-line redaction belt at the render."""
    from capybase.model_probes import (
        UNTRUSTED_BEGIN, UNTRUSTED_END)
    ids = ", ".join(c["id"] for c in chunks)
    return (
        "This merge conflict is ADDITIVE: both sides contribute code blocks "
        "and the open question is their correct ORDER relative to each other.\n\n"
        f"{current_label} blocks:\n{UNTRUSTED_BEGIN}\n"
        f"{render_chunk_list([c for c in chunks if c['side'] == 'current'])}\n"
        f"{UNTRUSTED_END}\n\n"
        f"{replayed_label} blocks:\n{UNTRUSTED_BEGIN}\n"
        f"{render_chunk_list([c for c in chunks if c['side'] == 'replayed'])}\n"
        f"{UNTRUSTED_END}\n\n"
        "Decide the order the blocks should appear in the merged result. "
        "Reason in 1-3 sentences, then answer with ONLY a JSON object:\n"
        '{"order": ["A1", "R1", "A2", "R2"], "glue": [{"after": "A1", "lines": ["short line"]}]}'
        "\n\nRules:\n"
        f"- \"order\" must contain EVERY block id exactly once (any of: {ids}).\n"
        f"- \"glue\" is optional; at most {max_glue_insertions} insertions, "
        f"each at most {max_glue_lines} short literal lines (each line at most "
        f"{_MAX_GLUE_LINE_CHARS} characters), each keyed by "
        '"after": <block id> or "start" or "end". Omit "glue" entirely if no '
        "new code is needed.\n"
        "- Never write block code in the answer — the blocks are inserted "
        "verbatim by the tool."
    )


def parse_splice_answer(
    text: str, chunks: list[dict[str, Any]], *,
    max_glue_insertions: int = _MAX_GLUE_INSERTIONS,
    max_glue_lines: int = _MAX_GLUE_LINES,
) -> tuple[list[str], list[dict[str, Any]]] | None:
    """Strict parse of the model's answer.

    Returns (order_ids, glue_insertions) or None on ANY violation: unparseable
    JSON, unknown id, missing id, duplicated id, oversized glue. The caller
    latches the unit to normal generation on None (factoring pattern).
    """
    if not text or not text.strip():
        return None
    # The answer follows a short reasoning preamble; take the JSON
    # object. RR-N-54 — THE GREEDY SPAN: the old r"\{.*\}" (DOTALL)
    # matched from the FIRST "{" to the LAST "}" — one all-encompassing
    # match, so ANY brace in the preamble ({block_a}, a code snippet,
    # an example dict) wrapped prose into the span, json.loads failed,
    # and the unit latched to whole-file generation. The candidate
    # cascade (the established parsers.py pattern): the last FENCED
    # block first, then every top-level BALANCED {...} last-first
    # (string-aware — braces inside JSON string values don't break
    # scanning); the first candidate that parses to a dict CARRYING
    # the order key wins — a balanced non-order dict in the preamble
    # falls through, the answer still found.
    from capybase.adapters.parsers import (
        _extract_fenced, _find_balanced_objects)
    fenced = _extract_fenced(text)
    candidates = [fenced] if fenced is not None else []
    candidates.extend(reversed(_find_balanced_objects(text)))
    obj = None
    for cand in candidates:
        try:
            parsed = json.loads(cand)
            if isinstance(parsed, dict) and _ORDER_KEY in parsed:
                obj = parsed
                break
        except json.JSONDecodeError:
            continue
    if obj is None:
        return None
    if not isinstance(obj, dict):
        return None
    order = obj.get(_ORDER_KEY)
    if not isinstance(order, list) or not order:
        return None
    known = {c["id"] for c in chunks}
    seen: set[str] = set()
    for cid in order:
        if not isinstance(cid, str) or cid not in known or cid in seen:
            return None
        seen.add(cid)
    if seen != known:
        return None  # every block must appear exactly once (pure ordering)
    raw_glue = obj.get(_GLUE_KEY, [])
    if raw_glue is None:
        raw_glue = []
    if not isinstance(raw_glue, list) or len(raw_glue) > max_glue_insertions:
        return None
    glue: list[dict[str, Any]] = []
    for g in raw_glue:
        if not isinstance(g, dict):
            return None
        anchor = g.get("after")
        lines = g.get("lines")
        # RR38-26: type-guard BEFORE the membership tests — json.loads
        # legitimately produces list/dict/int anchors (glue BETWEEN two
        # blocks is a natural model shape), `in set` on an unhashable
        # raised TypeError instead of the contracted None, and the
        # documented per-unit latch aborted the whole step's remaining
        # units through _resolve_unit's unguarded frames.
        if not isinstance(anchor, str) or (
                anchor not in known
                and anchor not in ("start", "end")):
            return None
        if (not isinstance(lines, list) or not lines
                or len(lines) > max_glue_lines
                or any(not isinstance(l, str) or "\n" in l or "\r" in l
                       or len(l) > _MAX_GLUE_LINE_CHARS
                       for l in lines)):
            return None
        glue.append({"after": anchor, "lines": [l for l in lines]})
    return [str(c) for c in order], glue



def materialize(
    chunks: list[dict[str, Any]],
    order: list[str],
    glue: list[dict[str, Any]],
) -> str:
    """Materialize the merged text: blocks joined verbatim in the chosen
    order. Two consecutive blocks from the SAME side that were adjacent in
    that side restore the blank separator the decomposition removed; cross-
    side joins butt directly. Glue insertions land at their anchors.
    """
    by_id = {c["id"]: c for c in chunks}
    out: list[str] = []
    emitted: list[dict[str, Any]] = []

    # RR21-10: the FILE's line-ending convention, decided across the
    # chunks — glue lines arrive from parsed JSON (model output or
    # heuristics), which carries NO carriage returns, and appending
    # them raw into a CRLF file mixed endings at every glue boundary
    # (git's safecrlf then rejects the staged file).
    is_crlf = any(bool(c.get("lines")) and c["lines"][-1].endswith("\r")
                  for c in chunks)

    def _format_glue_lines(lines: list[str]) -> list[str]:
        if not is_crlf:
            return lines
        return [l if l.endswith("\r") else l + "\r" for l in lines]

    def _sep_piece(c: dict) -> str:
        # RR16-23: the separator honors the chunk's line-ending
        # convention — a CRLF chunk's blank lines carry the carriage
        # return too (the old bare-LF separators mixed endings in a
        # CRLF file).
        crlf = bool(c["lines"]) and c["lines"][-1].endswith("\r")
        # an LF blank line is the join's own newline (piece "" per
        # EXTRA blank); a CRLF blank line needs its own "\r" (the
        # join still supplies the "\n"s) — hence the asymmetric count.
        if crlf:
            return ("\r\n" * (c["blanks_before"] - 1)) + "\r"
        return "\n" * (c["blanks_before"] - 1)

    def emit(cid: str) -> None:
        c = by_id[cid]
        if emitted:
            prev = emitted[-1]
            if prev["side"] == c["side"] and c["index"] == prev["index"] + 1:
                # The join contributes one newline on each side of this
                # piece, so an empty piece already yields one blank line;
                # extra blanks go here verbatim. RR40-27: a CONTIGUOUS
                # pair (blanks_before == 0) gets NO piece — the empty
                # piece itself is the one-blank separator, so appending
                # it spliced a blank line between adjacent statements.
                if c["blanks_before"] > 0:
                    out.append(_sep_piece(c))
        out.append("\n".join(c["lines"]))
        emitted.append(c)

    for g in glue:
        if g["after"] == "start":
            out.append("\n".join(_format_glue_lines(g["lines"])))
    for cid in order:
        # RR-F-21: the block emits FIRST — glue anchored "after" <cid>
        # lands AFTER the block's content (the old order fired the
        # glue before emit, putting it on the wrong side of its
        # anchor).
        emit(cid)
        # RR16-23 leg 2 DISPOSITION: the report wants the successor's
        # blank separator BEFORE the glue; the RR-F-21 pins freeze the
        # AFTER-glue placement deliberately (test_materialize_start_
        # and_end_glue_bracket_the_order). Kept as frozen.
        for g in glue:
            if g["after"] == cid:
                out.append("\n".join(_format_glue_lines(g["lines"])))
    for g in glue:
        if g["after"] == "end":
            out.append("\n".join(_format_glue_lines(g["lines"])))
    return "\n".join(out)


def _unit_local_line(accepted, err_line0: int):
    """Map an assembled-buffer line to ``(unit, cand, local_line)`` for the
    hunk rung — None when the line falls outside every unit's splice (the
    original's own lines are not ours to substitute).

    TRIAL-R94 (RF-811): relocated here from the orchestrator (then one
    byte under its size tripwire — this relocation was part of the
    headroom relief; the splice domain is this module's own — an
    assembled-buffer line IS a splice coordinate). The re-export shim
    in the orchestrator keeps the old import path alive."""
    if err_line0 is None or err_line0 < 0:
        return None
    pos = 0
    prev_end = -1
    for u, c in sorted(
            accepted,
            key=lambda p: (p[0].marker_span is None,
                           (p[0].marker_span or (0, 0))[0])):
        span = u.marker_span
        frag = (getattr(c, "resolved_text", "") or "").split("\n")
        if span is None:
            return (u, c, err_line0) if err_line0 < len(frag) else None
        start, end = span
        pos += start - (prev_end + 1)
        if pos <= err_line0 < pos + len(frag):
            return (u, c, err_line0 - pos)
        pos += len(frag)
        prev_end = end
    return None


def _hunk_substitute_at_line(
    frag_text: str, base_text: str, other_text: str, local_line: int,
) -> tuple[str, int, int] | None:
    """S28-275(b): the hunk-level substitution mechanics.

    The error line is located in the candidate's fragment, aligned to
    base via difflib opcodes; the region substituted is the maximal
    contiguous run of base range the OTHER side REWRITES (delete/replace
    opcodes) containing that position — a one-line rename swaps one line,
    a deleted block removes exactly the block. The whole-file side-pick
    needs the ENTIRE other splice to verify — structurally impossible
    when the other side carries its own era errors (0127) — this swaps
    ONLY the error-site region.

    Returns ``(new_frag_text, region_start, region_end)`` or None to
    decline: the line sits in a fragment-only insert (no base alignment
    to swap through — the point-edit rungs own those), the other side
    AGREES with base at the error site (nothing to substitute), the
    substitution is a no-op, or the region swallows most of the fragment
    (the side-pick's territory, already declined)."""
    from difflib import SequenceMatcher as _SM

    frag = frag_text.split("\n")
    base = base_text.split("\n")
    other = other_text.split("\n")
    if not frag or not base or not other:
        return None
    if not (0 <= local_line < len(frag)):
        return None
    bf = _SM(None, base, frag, autojunk=False).get_opcodes()
    # the base position aligned to the error line (None when the line is
    # a fragment-only insert — no base anchor to swap through)
    b_pos = None
    for tag, i1, i2, j1, j2 in bf:
        if j1 <= local_line < j2:
            if tag == "insert" or i2 <= i1:
                return None
            b_pos = i1 + (i2 - i1) * (local_line - j1) // (j2 - j1)
            break
    if b_pos is None:
        return None
    # the maximal contiguous non-equal runs of base→other (a run may
    # absorb an interleaved insertion — its lines join the substitution)
    runs: list[tuple[int, int, list[str]]] = []
    cur = None
    for otag, oi1, oi2, oj1, oj2 in _SM(
            None, base, other, autojunk=False).get_opcodes():
        if otag == "equal":
            if cur is not None:
                runs.append(cur)
                cur = None
            continue
        lines = other[oj1:oj2] if otag != "delete" else []
        if cur is not None and oi1 <= cur[1] + 1:
            cur = (cur[0], max(cur[1], oi2), cur[2] + lines)
        else:
            if cur is not None:
                runs.append(cur)
            cur = (oi1, oi2, lines)
    if cur is not None:
        runs.append(cur)
    run = next((r for r in runs if r[0] <= b_pos < r[1]), None)
    if run is None:
        return None  # the other side agrees with base at the error site
    w0, w1, repl = run
    # map the base range [w0, w1) to the fragment's coordinates via the
    # base→frag opcodes (proportional at the containing opcode's edges);
    # the run may span several opcodes (the candidate kept some of its
    # base lines verbatim), so the bounds accumulate across every
    # overlapping opcode — a delete maps its slice to a single frag
    # point and contributes no lower bound
    f_lo = f_hi = None
    for tag, i1, i2, j1, j2 in bf:
        if tag == "insert" or i2 <= i1:
            continue
        if w0 < i2 and w1 > i1:
            lo = max(w0, i1)
            hi = min(w1, i2)
            if tag != "delete":
                f2 = j1 + (j2 - j1) * (lo - i1) // (i2 - i1)
                f_lo = f2 if f_lo is None else min(f_lo, f2)
            f3 = j1 + (j2 - j1) * (hi - i1) // (i2 - i1)
            f_hi = f3 if f_hi is None else max(f_hi, f3)
    if f_lo is None or f_hi is None or f_hi <= f_lo:
        return None
    new_frag = frag[:f_lo] + repl + frag[f_hi:]
    if new_frag == frag:
        return None
    if (f_hi - f_lo) > max(1, int(0.6 * len(frag))):
        return None
    return "\n".join(new_frag), f_lo, f_hi


# TRIAL-R94-d (RF-811): relocated here from the orchestrator (the
# splice domain — a hunk substitution IS a splice operation); the
# re-export shim in the orchestrator keeps its import path and the
# s28 pins alive.
