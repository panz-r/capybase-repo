"""Adjudication prompts and whole-side adjudication heuristics (RF-811): the confidence floor, subsumption/whole-side prompt builders, the confidence wall _safe_conf (the RF-791 seam's neighborhood — extraction only).

Moved VERBATIM from orchestrator.py (byte-identical
bodies; the 2,000,000-byte tracked-file cap forced the split).
Extraction only — no behavior, contract, or journaling change.
The names stay re-importable from capybase.orchestrator (the
compatibility surface for the test suite's imports and the
monkeypatch seams that resolve through orchestrator's globals).
"""

from __future__ import annotations

from capybase.merge_intent import churn_near_tie
from capybase.whole_file_sides import _whole_side_churn

# S28-86 heuristic-hygiene: the adjudication-confidence floor shared by the
# side-collapse, whole-side, and subsumption adjudications — below it, an
# adjudicator verdict is "too weak to trust" and the conservative direction
# (accept the churn-based answer) applies. Documented at each call site;
# named here so the four sites cannot drift apart.
ADJUDICATION_CONFIDENCE_FLOOR = 0.70

# The confident-neither bar: the confidence above which a whole-side
# adjudicator's "neither" verdict (it named the woven class — both
# sides introduced real, non-overlapping work) arms ONE bounded
# model-merge round. Named beside the floor so its two seats cannot
# drift apart.
ADJUDICATION_CONFIDENT_NEITHER_FLOOR = 0.90


def _near_one_sided_takeover(
    base_text: str, sides: dict[str, str], *, threshold: int = 30,
) -> str | None:
    """F1 tier-1 (sprint-23): deterministic near-one-sided takeover.

    When one side's churn vs base is <= threshold (in the double-counted
    additions+deletions metric — the archaeology's 15-line "changed lines"
    maps to ~30 here), that side barely changed. The correct merge is the
    OTHER side wholesale. Rounds 10-13 verified 22 remaining-failure
    targets, 0/305 passing harmed, and the only false-fire lands at NEAR
    not a wrong PASS. Returns the side name to take, or None when both
    sides changed significantly (tier-2 territory: the LLM adjudicator)."""
    c = _whole_side_churn(base_text, sides.get("current", ""))
    r = _whole_side_churn(base_text, sides.get("replayed", ""))
    if min(c, r) <= threshold and max(c, r) > 0:
        # RR19-59: equal churn with DIFFERING sides is two-sided (the
        # doctrine needs asymmetry — "that side barely changed"); the
        # twin fix in mechanisms.F1Tier1Takeover.engage matches this.
        # Identical sides take either (same text, nothing erased).
        if c == r and sides.get("current", "") != sides.get("replayed", ""):
            return None
        # RR25-35: NEAR-symmetric is symmetric — 28-vs-30 churn (14
        # vs 15 changed lines) erased the smaller side's whole
        # rewrite without tier-2 ever seeing it; the shared near-tie
        # test _whole_side_heuristic and the churn takeover use.
        # min == 0 is the genuinely one-sided shape (a side equal
        # to base).
        if (min(c, r) > 0
                and sides.get("current", "") != sides.get("replayed", "")
                and churn_near_tie(c, r)):
            return None
        return "current" if c > r else "replayed"
    return None

def _safe_conf(value) -> float:
    """D2 (sprint-23): adjudication confidences arrive model-typed.

    The 4B intermittently returns an empty string (axum-0021: one repeat
    died on float(''), flipping a sim-1.0 case to majority-ESCALATE).
    Unparseable confidence is a low-confidence answer, never a crash.
    RR36-02's sweep (RF-723): NaN/inf/bool are unparseable too — a "nan"
    passed every `conf < 0.70` decline gate (NaN compares False) and the
    adjudication ACTED as confident.
    RR57-68: finite but OUT-OF-RANGE confidences (1.5, 99, -2.0) rode
    every floor gate unclamped — a 0-10-scale answer of 1 read as
    1.0-confident. Clamped to [0, 1]; the over-range side collapses to
    1.0 honestly, the negative to 0.0 (the decline direction)."""
    from capybase.numeric import finite_float
    return min(1.0, max(0.0, finite_float(value, 0.0)))

def _json_decision_footer(schema: str) -> str:
    """The decision-prompt footer shared by every adjudication prompt
    (audit-2 D4: four hand-rolled copies of this frame). ``schema`` is the
    literal JSON schema the model must emit — nothing else."""
    return f"Respond with ONLY a JSON object:\n{schema}"


def _fence_safe(text: str) -> str:
    """RR57-63: prompt-side fence sanitizing — side/diff text embedded
    RAW inside ```{lang}` arms let a compiling side's own markdown
    fences (template literals, test fixtures, docstrings) corrupt the
    prompt's fence structure from the injection point on (the model
    read the injected fence as prose, every following arm as
    mislabeled content — probes counted 8 fences where 4 belong).
    The sentinel rewrites interior ``` to acute-accent triples:
    visually near-identical, structurally unambiguous, and these arms
    are EVIDENCE for the verdict, never the merge payload (no
    round-trip to un-escape)."""
    return (text or "").replace("```", "\u00b4\u00b4\u00b4")


def _whole_side_adjudication_prompt(
    path: str, language: str | None,
    base_text: str, sides: dict[str, str],
    max_lines: int = 1200,
) -> str:
    """LLM adjudication prompt between two compiling whole-file sides."""

    def _clip(text: str) -> str:
        lines = text.splitlines()
        if len(lines) <= max_lines:
            return _fence_safe(text)
        return _fence_safe(
            "\n".join(lines[:max_lines])
            + f"\n... ({len(lines) - max_lines} more lines truncated)")

    lang = (language or "").strip()
    cur = _clip(sides.get("current", ""))
    rep = _clip(sides.get("replayed", ""))
    base = _clip(base_text)
    return f"""You are deciding the resolution of a git rebase conflict for `{path}`.

Region-level merging is IMPOSSIBLE for this file: the conflict file interleaves
both versions' code outside the conflict markers, so exactly one WHOLE version
must survive. Both versions below compile and pass their build. The common
ancestor (base) is included for context.

CURRENT — upstream, the branch being rebased onto:
```{lang}
{cur}
```

REPLAYED — the commit being replayed on top of current:
```{lang}
{rep}
```

BASE — common ancestor:
```{lang}
{base}
```

Pick the version that should survive as the merge result. Consider: which is
the more evolved form of the same work (consistent renames, newer API usage,
refined structure — typically the replayed commit's pass); versus which is a
deliberate larger change (massive deletion, rewrite) that the other side
predates and cannot subsume.

{_json_decision_footer('{"choice": "current" or "replayed", "confidence": <0.0-1.0>, "reason": "<one sentence>"}')}"""

def _loser_absent_lines(
    winner_text: str, loser_text: str, base_text: str,
    max_lines: int = 8,
) -> list[str]:
    """S30-175a: the loser's ADDED-vs-base lines that appear NOWHERE in the
    winner's file — deterministic delta-containment evidence.

    prusaslicer-0036: two 0.95+ adjudications took the replayed rewrite
    because a completeness-framed question ("which side provides more")
    always picks the bigger side; the loser's orthogonal init_paths refactor
    was invisible unless the model noticed it unaided in a clipped diff.
    This makes the delta explicit: the loser's unified-diff additions,
    non-blank, whose stripped form is absent from the winner's text —
    longest (most distinctive) first. Empty when the winner contains them
    all (genuinely subsumed). Re-indented BASE lines are not additions
    (subsumption_evidence.classify_loser_delta)."""
    from capybase.subsumption_evidence import classify_loser_delta

    delta = classify_loser_delta(winner_text, loser_text, base_text)
    return [line for line, _near in delta.absent[:max_lines]]

def _delta_evidence_block(
    loser_label: str, winner_label: str, evidence,
) -> str:
    """The rendered delta-containment evidence for the adjudication
    prompts: ``evidence`` is the absent-line list (the whole-side repair
    prompt) or a ``LoserDelta`` (the subsumption prompt — absent lines
    with the winner's nearest counterpart, plus what the winner's file
    and tree already cover). Empty (prompt byte-identical to legacy)
    when the winner contains all the loser's additions."""
    from capybase.subsumption_evidence import LoserDelta

    if isinstance(evidence, LoserDelta):
        delta, absent = evidence, evidence.absent
    else:
        delta, absent = None, [(l, None) for l in (evidence or [])]
    parts = []
    hard = [l for l, near in absent if not near]
    variants = [(l, near) for l, near in absent if near]
    if hard:
        # RR58-17: the hard rows ride outside fences like the variant
        # rows below — a loser line carrying ``` must not re-open one.
        shown = "\n".join(
            f"  + {_fence_safe(l.strip()[:100])}" for l in hard[:8])
        parts.append(
            f"### Deterministic evidence — {loser_label} ADDED "
            f"{len(hard)} line(s) vs BASE that appear NOWHERE in "
            f"{winner_label}'s file:\n{shown}\n"
            f"If these lines are functional (not cosmetic or dead code), "
            f"{winner_label} does NOT provide them — they must survive the "
            f"merge.\n")
    if variants:
        rows = []
        for line, near in variants[:6]:
            # RR58-17: the evidence rows ride OUTSIDE fences —
            # _fence_safe them like the arms (a side line carrying
            # ``` re-injects a fence into the act-on-verdict prompt).
            rows.append(f"  + {_fence_safe(line.strip()[:100])}")
            rows.append(
                f"      {winner_label} has: {_fence_safe(near[:100])}")
        parts.append(
            f"### Deterministic evidence — {len(variants)} more line(s) "
            f"{loser_label} added have a close variant in "
            f"{winner_label}'s file; compare each pair — a difference "
            f"that changes behavior must survive the merge:\n"
            + "\n".join(rows) + "\n")
    if delta is not None and (delta.covered or delta.moved_definitions):
        rows = []
        if delta.reformatted:
            rows.append(
                f"  - {delta.reformatted} re-indent or reformat code BASE "
                f"already had — not new work; {winner_label} restructured "
                f"or removed that code")
        if delta.comments:
            rows.append(f"  - {delta.comments} only add or change comments")
        if delta.moved:
            homes = sorted({p for _l, p in delta.moved})
            rows.append(f"  - {len(delta.moved)} appear verbatim in "
                        f"{winner_label}'s " + ", ".join(homes[:4]))
        if delta.adopted:
            idents = sorted({i for _l, ids, _p in delta.adopted
                             for i in ids})
            homes = sorted({p for _l, _i, ps in delta.adopted for p in ps})
            rows.append(
                f"  - {len(delta.adopted)} only introduce identifiers "
                f"{winner_label} already uses: " + ", ".join(idents[:8])
                + (f" (in {', '.join(homes[:4])})" if homes
                   else f" (in its own file)"))
        if delta.moved_definitions:
            by_home: dict[str, list[str]] = {}
            for name, home in delta.moved_definitions:
                by_home.setdefault(home, []).append(name)
            for home, names in sorted(by_home.items()):
                rows.append(
                    f"  - {winner_label} deleted these definitions from "
                    f"this file and they reappear in {home}: "
                    + ", ".join(names[:10]))
        head = (f"### Deterministic evidence — what {winner_label} "
                f"already covers")
        if delta.covered:
            head += (f": {delta.covered} more of {loser_label}'s added "
                     f"line(s) are not missing from it")
        parts.append(head + ":\n" + "\n".join(rows) + "\n"
                     + ("" if absent else
                        f"No line {loser_label} added is missing from "
                        f"{winner_label}.\n"))
    return "".join(p + "\n" for p in parts)

def _subsumption_adjudication_prompt(
    path: str,
    language: str | None,
    base_text: str,
    winner_side: str,
    winner_text: str,
    loser_text: str,
    max_diff_lines: int = 150,
    *,
    tree: dict | None = None,
    delta=None,
) -> str:
    """Mid-band subsumption adjudication prompt (jsonc-0004 class).

    Unlike ``_whole_side_adjudication_prompt`` (whole files, pick a side),
    this decides whether the LOSER's changes must survive the region merge
    or are superseded by the WINNER's rewrite. Diffs vs base, not whole
    files: the question is about the loser's edit set, and diff-shaped
    prompts fit the fragment budget the model handles best. Validated
    offline against the 45 active-corpus mid-band cases before wiring
    (the in-band test is ``merge_intent.midband_subsumption_gates``; the
    mechanism carries no flag).

    ``tree``: the winner's related files (subsumption_evidence.
    gather_winner_tree) — evidence for code the rewrite MOVED.
    ``delta``: a precomputed classify_loser_delta result (the caller
    journals its summary).
    """
    import difflib as _difflib
    from capybase.subsumption_evidence import classify_loser_delta

    if delta is None:
        delta = classify_loser_delta(winner_text, loser_text, base_text,
                                     tree=tree, language=language, path=path)

    def _clip_diff(side_text: str) -> str:
        lines = _difflib.unified_diff(
            base_text.splitlines(), side_text.splitlines(), lineterm="", n=2)
        body = list(lines)[2:]  # drop ---/+++ headers
        if not body and base_text != side_text:
            # RR57-68: splitlines is blind to terminators — an
            # EOL-only change must not render as an EMPTY arm
            return _eol_only_arm(base_text, side_text)
        if len(body) <= max_diff_lines:
            return _fence_safe("\n".join(body))
        return _fence_safe(
            "\n".join(body[:max_diff_lines])
            + f"\n... ({len(body) - max_diff_lines} more diff lines truncated)")

    lang = (language or "").strip()
    # The churn winner is nearly always current (upstream rewrite), but the
    # gates admit a replayed-side winner; label the blocks with their git
    # roles so "superseded -> winner verbatim" stays accurate either way.
    win_label = ("CURRENT (upstream, being rebased onto)" if winner_side == "current"
                 else "REPLAYED (the commit being applied on top)")
    lose_label = ("REPLAYED (the commit being applied on top)" if winner_side == "current"
                  else "CURRENT (upstream, being rebased onto)")
    win_short = "CURRENT" if winner_side == "current" else "REPLAYED"
    lose_short = "REPLAYED" if winner_side == "current" else "CURRENT"
    return f"""You are adjudicating a git rebase conflict for `{path}` where one side rewrote the file.

{win_label} rewrote the file heavily. Its changes vs the common ancestor BASE:
```{lang}
{_clip_diff(winner_text)}
```

{lose_label} made smaller changes. Its changes vs BASE:
```{lang}
{_clip_diff(loser_text)}
```

{_delta_evidence_block(lose_short, win_short, delta)}Keeping both sides' work is the default. Answer superseded only when the rewrite already covers every change the smaller side made — the evidence above shows what it covers and what it lacks. Decide which result is correct:

keep        — the smaller side's changes add functionality or fixes that the rewrite does not provide; they must survive the merge.
superseded  — the rewrite already provides the same behavior, deleted or moved the code the smaller side touched, or the smaller side's edits are cosmetic on regions the rewrite reformatted; the correct result is the rewriting side's file verbatim.

{_json_decision_footer('{"verdict": "keep" or "superseded", "confidence": <0.0-1.0>, "reason": "<one sentence>"}')}"""

def _clip_side_diff(base_text: str, side_text: str, max_diff_lines: int = 150) -> str:
    """Unified diff of one side vs the base, clipped (shared by the rung prompts)."""
    import difflib as _difflib

    body = list(_difflib.unified_diff(
        base_text.splitlines(), side_text.splitlines(), lineterm="", n=2))[2:]
    if not body and base_text != side_text:
        return _eol_only_arm(base_text, side_text)
    if len(body) <= max_diff_lines:
        return _fence_safe("\n".join(body))
    return _fence_safe(
        "\n".join(body[:max_diff_lines])
        + f"\n... ({len(body) - max_diff_lines} more diff lines truncated)")


def _eol_only_arm(base_text: str, side_text: str) -> str:
    """RR57-68: splitlines() is blind to line TERMINATORS — an
    EOL-only change (LF→CRLF) rendered as an EMPTY diff arm and the
    adjudicator was told "its changes vs BASE" over a body that
    showed nothing. Name the class and the two conventions."""
    def _conv(t: str) -> str:
        crlf = t.count("\r\n")
        return f"{crlf} CRLF / {t.count(chr(10)) - crlf} LF lines"
    return (f"(line-terminator-only change — no line-content "
            f"differences; base: {_conv(base_text)}, side: "
            f"{_conv(side_text)})")

def _whole_side_repair_prompt_single(
    path: str,
    language: str | None,
    base_text: str,
    sides: dict[str, str],
    ok_side: str,
) -> str:
    """One pristine side compiles, the other does not — take or decline?

    The whole-side repair rung's strong-signal branch: the spliced merge
    failed to compile, exactly one pristine side compiles. Taking that
    side verbatim is only correct when the FAILING side's changes are
    superseded by it — the same question the subsumption adjudication
    asks, so the verdict vocabulary is shared. ``keep`` declines the swap
    (the failing side carries essential work; repair/escalate instead).
    """
    lang = (language or "").strip()
    bad_side = "replayed" if ok_side == "current" else "current"
    ok_label = ("CURRENT (upstream, being rebased onto)" if ok_side == "current"
                else "REPLAYED (the commit being applied on top)")
    bad_label = ("REPLAYED (the commit being applied on top)" if ok_side == "current"
                 else "CURRENT (upstream, being rebased onto)")
    return f"""You are adjudicating a git rebase conflict for `{path}`.

The region-level merge of both sides FAILED to compile. Of the two pristine
whole-file versions, {ok_label} compiles cleanly and {bad_label} does not.

{ok_label}'s changes vs the common ancestor BASE (this version compiles):
```{lang}
{_clip_side_diff(base_text, sides.get(ok_side, ''))}
```

{bad_label}'s changes vs BASE (this version does NOT compile):
```{lang}
{_clip_side_diff(base_text, sides.get(bad_side, ''))}
```

Decide the correct outcome:

keep        — the non-compiling side's changes add functionality or fixes that the compiling side does not provide; they must be repaired into the merge rather than dropped.
superseded  — the compiling side already provides the same behavior, deleted the code the other side touched, or the other side's edits are cosmetic; the correct result is the compiling side's file verbatim.

{_json_decision_footer('{"verdict": "keep" or "superseded", "confidence": <0.0-1.0>, "reason": "<one sentence>"}')}"""

def _side_failure_block(side_failures) -> str:
    """S30-43(b): render the sides' own validation failures for the
    adjudicator — 0046's endorsement reasoned about compile necessity
    BLIND, and 0012's replayed side carried a known duplicate-method
    hard failure the prompt never saw. Compact, capped, honest when
    absent."""
    if not side_failures:
        return ""
    parts = []
    for side in ("current", "replayed"):
        # RR58-17: the failure rows ride outside fences too.
        msgs = [_fence_safe(str(m)[:120])
                for m in (side_failures.get(side) or [])[:3]]
        if msgs:
            parts.append(
                f"NOTE — the {side.upper()} side itself fails our "
                "validators standalone:\n" + "\n".join(
                    f"  - {m}" for m in msgs))
    return ("\n\n".join(parts) + "\n\n" if parts else "")

def _flip_dup_eradication(language, text, failures):
    """S30-43(a): the flip-rescue's eradication entry — delegates to
    the repair family's ONE implementation in verification.py (moved
    S30-50 so the file-gate ladder and the flip speak the same
    finder; the message gate accepts both diagnostic shapes)."""
    from capybase.verification import (
        _try_eradicate_duplicate_definitions as _edu,
    )
    # per-failure selection (S30-50b): joining the messages would let
    # the line cut's :line: anchor come from a DIFFERENT failure than
    # the redeclaration's — cutting the wrong line. The first
    # duplicate-diagnostic-bearing message anchors (RR40-33: the same
    # vocabulary the eradication gate accepts — gcc/clang's
    # 'redefinition of' was missing and the flip never anchored); the
    # joined string is the fallback for the validator's aggregate
    # shapes.
    from capybase.verification import _dup_def_diagnostic
    msgs = [str(getattr(f, "message", "") or "") for f in (failures or [])]
    anchor = next((m for m in msgs if _dup_def_diagnostic(m)), None)
    if anchor is None:
        anchor = "; ".join(msgs)
    return _edu(text, anchor, language)

def _whole_side_repair_prompt_both(
    path: str,
    language: str | None,
    base_text: str,
    sides: dict[str, str],
    side_failures: "dict[str, list[str]] | None" = None,
    composed_failures: "list[str] | None" = None,
) -> str:
    """Both pristine sides compile, the spliced merge does not — pick or decline.

    The rung's conservative branch: substituting a pristine side drops the
    other side's work entirely, so the adjudication gets an explicit
    ``neither`` escape — when the correct merge weaves both sides (the
    68.5%-woven class), the repair loop must keep its chance. ``neither``,
    a low-confidence answer, or an unparseable response declines the swap.

    FU-RR45c2: ``composed_failures`` carries the COMPOSED merge's own
    validation state — the artifact that actually failed. Without it the
    adjudicator's only per-artifact evidence was the SIDES' standalone
    verdicts, and prusaslicer-0089's endorsement reasoned over the
    REPLAYED side's standalone duplicate ("the REPLAYED version fails
    validation") instead of the composed buffer that actually failed —
    the comparison basis the choice is about.
    """
    lang = (language or "").strip()
    _composed_block = ""
    if composed_failures:
        # RR58-17: these rows ride outside fences too — the sides' arms
        # have closed by the time this block renders, so a validator
        # message quoting a fenced source line must not re-open one.
        _msgs = "\n".join(
            f"  - {_fence_safe(str(m)[:120])}" for m in composed_failures[:3])
        _composed_block = (
            "NOTE — the merge UNDER ADJUDICATION (the composed "
            "resolution this gate is judging) itself fails our "
            f"validators with:\n{_msgs}\n"
            "Judge the choice against THIS artifact's failure, not "
            "only the sides' standalone states.\n\n")
    return f"""You are adjudicating a git rebase conflict for `{path}`.

The region-level merge that weaves BOTH sides together FAILED to compile.
Both pristine whole-file versions below compile cleanly. The common
ancestor (base) is included for context.

CURRENT — upstream, the branch being rebased onto. Its changes vs BASE:
```{lang}
{_clip_side_diff(base_text, sides.get("current", ""))}
```

REPLAYED — the commit being replayed on top of current. Its changes vs BASE:
```{lang}
{_clip_side_diff(base_text, sides.get("replayed", ""))}
```

{_composed_block}{_delta_evidence_block("REPLAYED", "CURRENT", _loser_absent_lines(sides.get("current", ""), sides.get("replayed", ""), base_text))}{_delta_evidence_block("CURRENT", "REPLAYED", _loser_absent_lines(sides.get("replayed", ""), sides.get("current", ""), base_text))}{_side_failure_block(side_failures)}
Decide the correct outcome:

current     — the correct merge is CURRENT's file verbatim; REPLAYED's changes are superseded (already provided, cosmetic, or touching deleted code).
replayed    — the correct merge is REPLAYED's file verbatim; CURRENT's changes on this file are superseded.
neither     — the correct merge must weave BOTH sides' changes; the compile failure should be repaired in the woven merge instead of substituting a whole side.

{_json_decision_footer('{"choice": "current" or "replayed" or "neither", "confidence": <0.0-1.0>, "reason": "<one sentence>"}')}"""
