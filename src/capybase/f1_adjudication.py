"""F1 tier-2 (sprint-23): LLM subsumption adjudication for symmetric conflicts.

When both sides changed significantly (> 15 lines — tier-1 declined),
ask the model: does one side's version account for the other's intent,
or must both changes weave? The corpus prior is ~95% side-choice
(123:6 side:weave among passing churn>15 cases), and the failure-path
gate means the adjudicator only sees weaves that already failed.

Prompt design reuses the existing whole-side adjudication's structure
(keep/weave/delete) but asks the F1 triage explicitly (SIDE vs WEAVE,
not CURRENT vs REPLAYED between two compiling candidates).
"""
from __future__ import annotations

from capybase.adjudication_prompts import _fence_safe

import json
import math
import re


def f1_tier2_prompt(
    path: str,
    base_text: str,
    current: str,
    replayed: str,
    max_chars: int = 6000,
) -> str:
    """The F1 subsumption adjudication prompt (sprint-24 diff-centered).

    Sprint-23's version clipped the full sides to 6000 chars, which hid
    the actual differences for large files (protobuf-0051: the model saw
    "identical" snippets and defaulted to the wrong side). This version
    shows ONLY the changed regions (unified diff hunks with context),
    which is small regardless of file size and carries 100% of the
    semantic signal needed for the subsumption judgment.
    """
    import difflib

    # Compute the diff between current and replayed
    diff_lines = list(difflib.unified_diff(
        current.splitlines(), replayed.splitlines(),
        fromfile="CURRENT", tofile="REPLAYED", lineterm=""))

    # If the diff is small enough, show it in full
    diff_text = "\n".join(diff_lines)
    if len(diff_text) > max_chars:
        # Show only the first N hunks (each hunk is a changed region)
        hunks = []
        current_hunk = []
        for line in diff_lines:
            if line.startswith("@@"):
                if current_hunk:
                    hunks.append("\n".join(current_hunk))
                current_hunk = [line]
            elif current_hunk:
                current_hunk.append(line)
        if current_hunk:
            hunks.append("\n".join(current_hunk))
        # Take hunks until we hit the char limit
        # RR25-24: the header rides the TRUNCATED form too — the
        # hunk collector starts at the first @@, so truncation
        # silently stripped '--- CURRENT/+++ REPLAYED' and the
        # model never learned which sign names which side
        header = "--- CURRENT\n+++ REPLAYED\n"
        result = []
        total = len(header)
        for hunk in hunks:
            if total + len(hunk) > max_chars:
                # RR17-07: a first hunk ALONE over the budget still
                # yields its bounded PREFIX — the old all-or-nothing
                # admission left the "actual conflict" block as a
                # bare more-hunks marker with ZERO diff content (a
                # single oversized structural-change hunk), and the
                # adjudicator judged a conflict it could not see.
                # The prefix policy matches _changed_regions below.
                if not result:
                    result.append(
                        hunk[:max(0, max_chars - total)]
                        + "\n... [hunk truncated]")
                break
            result.append(hunk)
            total += len(hunk) + 1
        diff_text = header + "\n".join(result)
        if len(hunks) > len(result):
            diff_text += f"\n... ({len(hunks) - len(result)} more hunks)"

    # Also compute what each side changed vs base (for context)
    cur_changes = _changed_regions(base_text, current, "CURRENT")
    rep_changes = _changed_regions(base_text, replayed, "REPLAYED")

    return f"""You are deciding the resolution of a git rebase conflict for `{path}`.

The merge has FAILED validation and deterministic repairs could not fix it.
Both sides changed significantly from the base. Answer: should one side's
version be taken WHOLESALE, or must both sides' changes be woven together?

- Choose a SIDE (current or replayed) when one side's version already
  accounts for the other side's intent — it includes the equivalent change,
  refines/replaces it, or the other side's change is cosmetic/obsolete
  relative to it.
- Choose WEAVE when both sides made genuinely independent changes that both
  need to survive.

WHAT CURRENT CHANGED (vs the common ancestor):
```
{_fence_safe(cur_changes)}
```

WHAT REPLAYED CHANGED (vs the common ancestor):
```
{_fence_safe(rep_changes)}
```

DIFF BETWEEN CURRENT AND REPLAYED (the actual conflict):
```
{_fence_safe(diff_text)}
```

Respond with JSON only: {{"decision": "current" | "replayed" | "weave",
"confidence": 0.0-1.0, "reason": "one sentence"}}
"""


def _changed_regions(base_text: str, side_text: str, label: str,
                     max_chars: int = 2000) -> str:
    """Summarize what a side changed vs the base (compact diff hunks)."""
    import difflib
    from capybase.conflict_model import SIDE_LABEL_BASE
    diff = list(difflib.unified_diff(
        base_text.splitlines(), side_text.splitlines(),
        fromfile=SIDE_LABEL_BASE, tofile=label, lineterm=""))
    # Filter out the header lines (---, +++) and empty diffs
    hunks = []
    current_hunk = []
    for line in diff:
        if line.startswith("@@"):
            if current_hunk:
                hunks.append("\n".join(current_hunk))
            current_hunk = [line]
        elif current_hunk:
            # RR25-24: the file headers only exist BEFORE the
            # first @@ (excluded by the falsy current_hunk) — the
            # old '---'/'+++' startswith filter sat INSIDE the
            # hunk and silently deleted changed code: a removed
            # source line starting '--' (--x, --flag, -- comment,
            # a YAML '---') diffs to '---x' and vanished
            current_hunk.append(line)
    if current_hunk:
        hunks.append("\n".join(current_hunk))

    if not hunks:
        return "(no changes from base)"
    result = "\n".join(hunks)
    if len(result) > max_chars:
        result = result[:max_chars] + "\n... (truncated)"
    return result


#: RR22-08: the vocabulary keywords in arrival order — 'both' rides
#: weave; the FIRST keyword in a decorated phrase is the operative one
#: ("current over replayed" is current, "replayed over current" is
#: replayed).
_F1_CHOICE_KW = re.compile(r"\b(weave|both|current|replayed)\b")
#: a keyword NEGATED before it is an abstention, never a choice.
#: RR42-14: contractions ("don't take current", "won't", "shouldn't")
#: and the neg-quantifier "no" ("no current") negate too — they sat
#: outside the wall and AUTHORIZED the side the model rejected.
_F1_CHOICE_NEG = re.compile(
    r"\b(?:neither|not|no|never|rather\s+than|instead\s+of)\b"
    r"|n't\b|n’t\b")


def _resolve_f1_ballot(parsed: dict)         -> "tuple[str, float, str] | None":
    """One decoded ballot dict -> (choice, conf, reason), or None
    when its decision does not resolve (a schema echo, a null, a
    vocabulary the model decorated beyond recognition)."""
    choice = str(parsed.get("decision", "")).strip().lower()
    if choice not in ("current", "replayed", "weave"):
        # RR22-08: models decorate the vocabulary ("choice:
        # current", "current side", "merge both") and the
        # exact-match check threw the adjudication away. Every
        # vocabulary keyword is a candidate — EXCEPT negated
        # within its own clause ("not current", "neither current
        # nor replayed"): a mangled parse may only ABSTAIN, never
        # authorize the side the model rejected (the RR21-63
        # confidence law's parser cousin). RR25-24: negation is
        # judged per CLAUSE (back to the previous comma/semi) —
        # the first-match-only form read "not current, choose
        # replayed" as negated-current and ABSTAINED instead of
        # taking the plain "replayed" in the next clause
        for m in _F1_CHOICE_KW.finditer(choice):
            clause = choice[:m.start()]
            cut = max(clause.rfind(","), clause.rfind(";"))
            window = clause[cut + 1:] if cut >= 0 else clause
            if _F1_CHOICE_NEG.search(window):
                continue
            kw = m.group(1)
            choice = "weave" if kw == "both" else kw
            break
    # RR14-13: qualitative labels ("high") and formatting noise
    # (" ", "0,95") must not abort the parse — the DECISION and
    # REASON are valid; an unmeasurable confidence reads as
    # neutral 0.0. RR42-14: the old note claimed "the callers gate on
    # it, never authorize on it" — the live caller (orchestrator's
    # whole-side tier-2 seat) AUTHORIZES a wholesale side pick at
    # conf >= 0.70, so every unmeasurable form must read below it.
    # That wall covers the BOOL form too: JSON `true` decodes to
    # Python's True — truthy past the `or 0.0`, and float(True) is
    # 1.0, finite and in range, which cleared the caller's bar on a
    # ballot that measured nothing. The twin seats read this field
    # through _safe_conf, whose wall refuses a bool by name (the
    # consensus tie-break refuses them for the same reason); a bool
    # is not a measurement and reads neutral 0.0 here too (`false`
    # always did).
    _raw = parsed.get("confidence", 0.0)
    if isinstance(_raw, bool):
        conf = 0.0
    else:
        try:
            conf = float(_raw or 0.0)
        except (ValueError, TypeError):
            conf = 0.0
    # RR25-24: NaN escapes every threshold comparison downstream
    # (the RR25-02 law's parser cousin) — non-finite reads neutral.
    # RR42-14: so does OUT-OF-RANGE — the old clamp turned a
    # percentage-form 60 into a MAXIMAL 1.0 that cleared the caller's
    # 0.70 authorization bar on a ballot scored 0.6; a value outside
    # [0, 1] is a unit error, not certainty.
    if not math.isfinite(conf) or not 0.0 <= conf <= 1.0:
        conf = 0.0
    reason = str(parsed.get("reason", ""))[:200]
    if choice in ("current", "replayed", "weave"):
        return (choice, conf, reason)
    return None


def parse_f1_tier2_response(raw: str) -> tuple[str, float, str] | None:
    """Parse the adjudication response. Returns (choice, conf, reason) or None.

    RR7-35: the old ``\\{[^{}]*\\}`` regex could not nest — a reason
    explaining itself with code (``matches fn setup() {}``) truncated
    the match to the inner brace pair, parsed ``{}``, and the valid
    adjudication declined as unparseable. raw_decode at each ``{``
    carries the JSON grammar (string-aware, nesting-aware); the first
    decoded dict whose decision RESOLVES wins. RR25-24: a schema echo
    (``{"decision": null}`` / ``""``) before the real ballot no longer
    ends the scan — the old first-dict-with-the-key break returned
    None and threw the model's actual answer away."""
    text = (raw or "").strip()
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            d, _ = decoder.raw_decode(text, i)
        except json.JSONDecodeError:
            continue
        if not (isinstance(d, dict) and "decision" in d):
            continue
        resolved = _resolve_f1_ballot(d)
        if resolved is not None:
            return resolved
    return None
