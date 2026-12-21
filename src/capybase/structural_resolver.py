"""Deterministic structural conflict resolution.

A safe, LLM-free pre-resolver that runs BEFORE the model. It attempts to produce
a correct merged text from base + current + replayed using provably-safe rules.
The early rules are exact (no guess); the later union/value rules use a
deterministic 'newer' or ordered-union heuristic, but a wrong guess is still
caught by the validation pipeline and falls through to the LLM — see the safety
contract below. The complete dispatch order lives in :func:`resolve_structurally`;
the core rules are (an honest summary — the full, current order
lives in ``resolve_structurally`` itself, which adds the text-additive,
lint, insertion-within-deletion, convergent-addition, and mini-conflict
forms around these):

1. **delete_side** — one side deleted and the other is empty/base → take the
   surviving side (handles modify/delete).
2. **identical_sides** — current and replayed normalized-equal → emit that side.
2.1. **ws_equivalent_sides** (TRIAL-R85, nlohmann-0052 #s0) — the sides carry
   the SAME token sequence with different layout (a rebot/reformat table in
   compact vs expanded style); in languages where a newline is provably not a
   semantic boundary, take current (the target tree's style). Zero model calls.
3. **one_sided_change** — only one side diverged from base → take the changed
   side; the other conceded. Resolves a large fraction of real conflicts.
4. **disjoint_edits** — both sides changed, but on NON-overlapping line ranges
   within the hunk → merge both edits.
   No overlap means no semantic conflict at this granularity.
5. **zealous_merge** — per-base-line 3-way merge. Where git's coarse hunk
   groups adjacent edits into one conflict, this aligns each side against base
   line-by-line and resolves every region that is agreed (both made the same
   change) or one-sided (one side conceded a sub-region the other touched).
   Returns None the moment it hits a genuine two-sided disagreement or an
   ambiguous pure insertion. This is the rule that catches the case
   ``disjoint_edits`` must refuse: two edits that *overlap* in base-line span
   yet are still safe because one side matches base there.
8. **fragment_superset_merge** (LATE FALLBACK, after mechanical_reapply) — one side is pure insertions over base
   (a verbatim superset), the other modified base preserving its line
   count: union them (splice the runs into the modifier at base
   anchors). NOT gated by the shape router — the signature-fragment
   shape (a param line added on one branch, the return type changed on
   the other) routes ``rewrite_vs_edit`` by the imbalance heuristic,
   which rightly skips token splices but wrongly took this whole-line
   union with it (TRIAL-R80, serde-0040's unit 9 — the oracle's exact
   answer, no model call).
6. **entity_disjoint** / **refactoring_aware_merge** — entity-level
   counterparts of (4)/(5): partition the conflict by top-level entity and
   merge disjoint entity changes; when an overlap is purely a rename-vs-body-
   modify split, compose the renamer's header with the modifier's body.
7. **token_disjoint** — line-level generalization of (4) for token-aligned
   within-line edits.
9. **text_value_resolution** — pure-prose value bumps (CHANGELOG headings,
   release notes) where there are no braces/``=``; takes the
   lexicographically-later token. Declines when one side is version-like and
   the other is prose (a heading reorganization, not a bump).
10. **dependency_version_resolution** — TOML ``name = "X.Y.Z"`` (incl. inline
   tables and fenced TOML in Markdown) version-bump conflicts the prose rule's
   brace gate excludes; takes the semver-greater version.
11. **list_union / dict_union / insertion_union** — both sides append distinct
    items/keys/lines at the same anchor; an opinionated deterministic ordering
    (current-appends before replayed-appends) resolves them.

Safety contract: every resolution this produces is STILL run through the full
validation pipeline (markers/splice/AST/syntax) by the orchestrator before being
accepted. If validation fails, the orchestrator falls through to the LLM. So
this module can only ever REDUCE LLM load on trivially-resolvable conflicts; it
can never produce a worse merge than the model would. A wrong guess is caught
and discarded, not applied.

All functions are pure (no I/O, no model, no git) so the rules are exhaustively
unit-testable. Line-diffing uses histogram diff (:mod:`capybase.diff`) — no new
dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Literal

from capybase.conflict_model import ConflictUnit, reembed_in_placement
from capybase.diff import line_matcher
from capybase.merge_intent import classify_side, direction
from capybase.langs import is_c_family

Rule = Literal[
    "identical_sides", "ws_equivalent_sides",
    "one_sided_change", "disjoint_edits", "zealous_merge",
    "entity_disjoint", "token_disjoint", "delete_side",
    # Refactoring-aware composition (RefMerge): when entity_disjoint
    # DECLINED on overlap, but the overlap is entirely a clean rename-vs-body-
    # modify partition, compose the renamer's header with the modifier's body.
    "refactoring_aware_merge",
    # Mechanical re-application: when one side's edits are purely small token
    # substitutions (API rename, lint) and the other side rewrote the region
    # wholesale, take the rewriter's text and re-apply the mechanical
    # substitutions onto it (where the anchors survive).
    "mechanical_reapply_merge",
    # Easy-merge union rules (the gap every prior rule declines): both sides
    # append distinct items to a collection, or insert distinct lines at the
    # same anchor. An opinionated, deterministic ordering (current-appends
    # before replayed-appends) resolves them; a wrong guess still fails the
    # validation pipeline and falls through to the LLM, so the policy is safe.
    "list_union", "dict_union", "brace_union", "insertion_union",
    # C/C++ preprocessor directive dedup: when both sides add the SAME #include/
    # #define, insertion_union declines (shared addition). directive_union
    # collapses the duplicate to one copy. C/C++ only.
    "directive_union",
    # Value-resolution rules for prose/config conflicts the code-shaped rules
    # above decline. text_value_resolution handles pure-prose bumps (no
    # braces/=); dependency_version_resolution handles the TOML inline-table
    # shape (Cargo.toml, fenced-TOML-in-markdown) the prose rule's brace gate
    # excludes. Both take the semver/lexicographic 'newer' value.
    "text_value_resolution", "dependency_version_resolution",
    "text_additive_union", "lint_vs_refactor", "lint_transform",
    "insertion_within_deletion", "fragment_superset_merge",
    "convergent_addition_merge", "partial_disjoint_merge",
    "mini_conflict", "mini_conflict_deterministic",
]


@dataclass(frozen=True)
class StructuralResolution:
    """Result of an attempted deterministic resolution.

    ``resolved`` is None when no rule applied (the caller falls through to the
    LLM). When non-None, ``rule`` names which safe rule produced it (for
    auditing/journaling) and ``text`` is the block-interior resolved text, in the
    same shape an LLM candidate's ``resolved_text`` takes (it splices identically).

    ``deferred_core`` carries a mini-conflict's 3-way texts (base, current,
    replayed) when ``partial_disjoint_merge`` resolved the deterministic tails
    but couldn't resolve the overlap core. The orchestrator feeds ONLY the core
    to the LLM (a tiny prompt) and patches the result back into the resolved text.
    ``deferred_core_offset`` is the character offset of ``core_cur`` within
    ``text`` — needed because ``core_cur`` (e.g. a lone ``}``) may appear in the
    reconstructed tails too, so the orchestrator cannot find it by searching.
    """

    rule: Rule | None
    text: str | None
    deferred_core: tuple[str, str, str] | None = None
    deferred_core_offset: int | None = None

    @property
    def resolved(self) -> bool:
        return self.text is not None


def intent_coverage_score(
    candidate: str, base: str, current: str, replayed: str,
) -> float:
    """Fraction of side-specific lines preserved in the candidate.

    Computes the ratio of lines added by each side (relative to base) that
    survive in the candidate's resolved text. Returns the minimum of the two
    sides' coverage ratios — the worst-case side preservation. A score of 1.0
    means all side-specific additions are present; 0.0 means none survived.

    Used to rank LLM candidates: among candidates that pass validation, prefer
    the one that preserves more of both sides' intent. This directly targets
    the sim gap where the model drops lines the oracle kept.
    """
    # RR39-82: MULTISET counts, not sets — a side adding three
    # identical lines (step(); step(); step();) collapsed to one
    # element, a candidate keeping ONE scored 100% coverage (and a
    # base already carrying the line made every addition of it
    # invisible). Counter arithmetic keeps multiplicity.
    from collections import Counter as _Counter
    _c = lambda t: _Counter(  # noqa: E731
        l.strip() for l in t.split("\n") if l.strip())
    base_counts, cand_counts = _c(base), _c(candidate)
    cur_added = _c(current) - base_counts
    rep_added = _c(replayed) - base_counts

    def _cov(added: "_Counter") -> float:
        if not added:
            return 1.0
        overlap = sum(min(n, cand_counts.get(line, 0))
                      for line, n in added.items())
        return overlap / sum(added.values())

    return min(_cov(cur_added), _cov(rep_added))


#: Languages where LEADING WHITESPACE is semantic (scope, not style).
#: Reuse-proposal P0 (verified 2026-09-04): the old all-languages
#: normalize collapsed each line's leading whitespace, so
#: ``if ready:/    start()/stop()`` vs the same with ``stop()`` indented
#: normalized IDENTICALLY — identical_sides could merge the sides and
#: one_sided_change could discard an indentation change that moved a
#: statement's scope.
from capybase.langs import any_of as _lang_any_of

_INDENTATION_SEMANTIC = _lang_any_of(
    "python", "yaml", "makefile", "elm", "haskell",
    "coffee", "haml", "slim", "jade", "stylus",
)


def _normalize(text: str, language: str | None = None) -> str:
    """Whitespace-only normalization for the identical-sides check.

    We do NOT use quality.py's punctuation-stripping normalize here: for
    "are the two sides the same change?" we want to ignore incidental whitespace
    (trailing spaces, line-ending differences) but NOT rewrite structural
    punctuation, since that could mask a real difference.

    CRITICAL: newline boundaries are PRESERVED. Collapsing newlines to spaces
    masks semantic divergence in Python (``return foo`` is one statement;
    ``return\\nfoo`` is two — both parse as valid Python with DIFFERENT ASTs).
    The prior ``" ".join(text.split())`` collapsed newlines, so two sides
    differing only by ``\\n`` vs space were treated as identical, silently
    picking one and dropping the other's structural intent. Now each line is
    independently whitespace-stripped, with newline boundaries preserved.

    LANGUAGE-AWARE (reuse design stage 1): for indentation-semantic
    languages (Python, YAML, Makefiles, ...) LEADING whitespace is
    preserved — ``stop()`` at module scope and inside an ``if`` are
    different programs. Brace-family languages keep the full horizontal
    collapse (indentation is style there); unknown text gets the
    conservative full collapse too pending per-language declarations
    (the proposal's no-assumed-syntax principle).
    """
    if not text:
        return ""
    lang = (language or "").strip().lower()
    if lang in _INDENTATION_SEMANTIC:
        # Preserve leading whitespace; normalize only each line's tail
        # (trailing space, collapsed runs AFTER the indent).
        out = []
        for line in text.split("\n"):
            stripped = line.lstrip()
            if not stripped:
                out.append("")
                continue
            indent = line[: len(line) - len(stripped)]
            out.append(indent + " ".join(stripped.split()))
        return "\n".join(out)
    lines = text.split("\n")
    # Strip trailing/leading space within each line, collapse runs of
    # spaces/tabs to a single space — but keep newlines as line separators.
    return "\n".join(" ".join(line.split()) for line in lines)


#: C++ alternative tokens (ISO C++ §16.4) that are syntactically equivalent to
#: their symbolic counterparts. A side whose ONLY changes are these token
#: substitutions + whitespace/formatting is a mechanical lint pass, not a
#: semantic change. Normalizing them collapses a "purely lint" side back to the
#: base text — exposing the lint-vs-refactor conflict shape.
_CPP_ALT_TOKEN_MAP: dict[str, str] = {
    "and": "&&", "or": "||", "not": "!", "not_eq": "!=",
    "bitand": "&", "bitor": "|", "xor": "^", "compl": "~",
    "and_eq": "&=", "or_eq": "|=", "xor_eq": "^=",
}
_CPP_ALT_TOKEN_RE = re.compile(
    r"\b(" + "|".join(_CPP_ALT_TOKEN_MAP) + r")\b"
)
_LINT_TOKEN_RE = re.compile(r"\w+|[^\w\s]")

#: The lint-frequency gate: a transform seen this many times in ONE side's
#: diff makes that side the lint pass. Two rungs apply the same test — the
#: dispatch's lint_transform fallback and _try_lint_transform's frequency
#: path — and must agree, so the bar is named once here.
_LINT_TRANSFORM_MIN_FREQ = 5

#: The file-level aggregate's own bar: a transform seen this many times
#: TOTAL across a file's units is promoted to a file-level transform.
_LINT_FILE_TRANSFORM_MIN_FREQ = 5


def _normalize_cpp_lint(text: str, lang: str | None = None) -> str:
    """Normalize C++ lint/formatting to detect purely cosmetic changes.

    Replaces C++ alternative tokens (``and``→``&&``, ``or``→``||``, etc.) and
    tokenizes to ignore ALL whitespace/punctuation-spacing differences. Two
    texts that differ ONLY in alternative tokens and formatting produce the
    same normalized form.

    For non-C/C++ languages, only tokenization is applied (the alternative-token
    replacement is C++-specific — Python's ``and``/``or`` are keywords, not
    operator aliases).
    """
    if not text:
        return ""
    # The C-family membership is langs.is_c_family's to name — a hand tuple
    # here grew suffix spellings ("h", "hpp", "cxx", "hxx") the language map
    # never produces, and normalization is the C/C++-only substitution.
    if is_c_family(lang):
        text = _CPP_ALT_TOKEN_RE.sub(
            lambda m: _CPP_ALT_TOKEN_MAP[m.group(1)], text)
    return " ".join(_LINT_TOKEN_RE.findall(text))


#: TRIAL-R85 (nlohmann-0052 #s0): languages where a newline is provably
#: NOT a semantic boundary (brace/semicolon families). The
#: ws-equivalent-sides rule folds away ALL whitespace — newlines
#: included — so it must never fire where a line break changes the
#: program (the _INDENTATION_SEMANTIC set) or the rendering (prose/
#: markdown: a paragraph break IS content). Unknown/None declines
#: (no assumed syntax — the no-assumed-syntax principle).
_WS_EQUIV_LANGUAGES = _lang_any_of(
    "c", "cpp", "rust", "go", "java", "javascript", "typescript",
)

#: Degenerate-fragment floor: a token-equal match under 8 tokens is a
#: coincidence-prone splinter, not a reformat table (the live case
#: carried ~1000 tokens per side).
_WS_EQUIV_MIN_TOKENS = 8


def _try_ws_equivalent_sides(
        current: str, replayed: str, *, lang: "str | None") -> "str | None":
    """TRIAL-R85 (nlohmann-0052 unit #s0): the reformat conflict.

    The live shape: base EMPTY, current = the rebot ``yybm`` lexer
    table in 55-line compact style, replayed = the SAME table in
    155-line expanded style — identical tokens, different layout.
    identical_sides declines (its ``_normalize`` preserves newline
    boundaries — correctly, for Python); every union/mechanical rule
    declines (no shared base to anchor on); the model path then
    starves on the window (the unit's sides alone ate 4298t of the
    8192t window; four draws truncated to ≤248 bytes) and the case
    escalated with markers.

    THE RULE: when both sides carry the SAME token sequence under
    the lint tokenizer (all whitespace — newlines included — folded
    away, C++ alternative tokens canonicalized) in a language where
    a newline is provably not a semantic boundary, the sides are the
    same program in two layouts: take CURRENT (the target tree's own
    style — the merge result lives in the target). Macro
    line-continuations are safe by construction: the tokenizer keeps
    the backslash as a token, so a continuation and its joined form
    normalize DIFFERENTLY and the rule declines. A wrong guess
    cannot ship regardless — the module contract still runs every
    resolution through the full validation pipeline.
    """
    if not lang or lang not in _WS_EQUIV_LANGUAGES:
        return None
    if not current.strip() or not replayed.strip():
        return None
    if current == replayed:
        return None  # identical raws are identical_sides' territory
    cur_t = _normalize_cpp_lint(current, lang)
    rep_t = _normalize_cpp_lint(replayed, lang)
    if cur_t != rep_t:
        return None
    if len(cur_t.split()) < _WS_EQUIV_MIN_TOKENS:
        return None  # degenerate splinter
    return current


def _try_lint_vs_refactor(
    base: str, current: str, replayed: str, *, lang: str | None = None,
) -> str | None:
    """Resolve a lint-vs-refactor conflict by taking the semantic side verbatim.

    When one side's changes are PURELY mechanical lint (C++ alternative tokens,
    whitespace, template spacing) and the other side makes a real semantic
    change, the lint side carries no unique intent — the correct merge takes
    the semantic (refactor) side verbatim, preventing the Frankenstein merges
    the LLM produces when it tries to combine old-API code with new-API code.

    Detection: normalize both sides + base via ``_normalize_cpp_lint``. If one
    side's normalized tokens are a contiguous subsequence of the base's (or
    equal when both are hunk-sized), that side is purely lint. Take the other.

    The subsequence check handles the common case where ``base`` is the full
    file (481 lines) while ``current``/``replayed`` are tiny conflict hunks
    (2–7 lines) — diff3 refinement isn't always stored, so the resolver passes
    the full-file base. Equality would never match; token-aligned containment
    finds the base region that the lint side corresponds to.

    Declines (returns ``None``) when:
    - Both sides are lint (no real conflict — other rules handle).
    - Neither is lint (both semantic — genuine conflict for the LLM).
    """
    base_n = _normalize_cpp_lint(base, lang)
    if not base_n:
        return None  # no base to compare against
    cur_n = _normalize_cpp_lint(current, lang)
    rep_n = _normalize_cpp_lint(replayed, lang)

    def _lint_match(side_n: str) -> bool:
        """True if side_n's normalized tokens are in base_n (equality or
        token-aligned contiguous subsequence)."""
        if not side_n:
            return False
        if side_n == base_n:
            return True
        # Token-aligned containment: wrap in spaces so partial-token matches
        # ('a' in 'aa') are rejected. ' a ' in ' aa ' → False; ' b ' in
        # ' aa b ' → True.
        return f" {side_n} " in f" {base_n} "

    # A side is "lint" only if it CHANGED from base (standard whitespace
    # normalization) AND the change is purely cosmetic (lint normalization).
    # A side identical to base is NOT lint — it's just unchanged, and
    # one_sided_change handles it.
    # RR51-13 (RF-948): the rule already CARRIES lang — thread it into
    # the changed-ness compares too (the one-arg full collapse reads a
    # Python scope move as "unchanged", and the lint branch would then
    # take the other side verbatim, silently dropping it)
    cur_changed = _normalize(current, lang) != _normalize(base, lang)
    rep_changed = _normalize(replayed, lang) != _normalize(base, lang)
    # RR51-13 (the lint threading's other half): in an
    # indentation-semantic language an INDENTATION-ONLY delta is a
    # scope change, not lint — without this guard the lint branch took
    # the other side verbatim and silently dropped it (the standing
    # one_sided_change-respects-python-indentation law)
    def _indent_only(side: str) -> bool:
        # RR52-02: the delta must be whitespace-ONLY — equality with
        # ALL whitespace removed, not the old lstrip-joined compare
        # (pure LEADING deltas only). An indent move plus ONE
        # intra-line space (`start()` → `start( )`) defeated the old
        # guard, routed lint, and the rule shipped the unchanged
        # side's indentation — the scope move dropped, the exact
        # outcome the Phase-0b commit claimed closed. (The finding's
        # literal `" ".join(...)` blueprint fails its own probe — the
        # intra-paren space survives as a join separator; `""`-join
        # is the precise whitespace-only semantics.)
        if (lang or "").strip().lower() not in _INDENTATION_SEMANTIC:
            return False
        return "".join(side.split()) == "".join(base.split())

    def _deletes_substantive(side: str) -> bool:
        """RR57-56: lint candidacy requires the side's raw line ops to
        carry no pure DELETE of substantive lines — a head/tail
        deletion is token-contiguous in base and read as "lint",
        reverting the deletion wholesale one rung after delete_side
        deliberately declined to force the LLM judgment. REPLACES are
        the token substitutions lint exists to certify (same lines,
        new tokens); only net line deletions disqualify."""
        _b, _s = base.splitlines(), side.splitlines()
        return any(
            any(l.strip() for l in _b[i1:i2])
            for tag, i1, i2, _j1, _j2
            in line_matcher(_b, _s).get_opcodes()
            if tag == "delete")

    cur_is_lint = (cur_changed and _lint_match(cur_n)
                   and not _indent_only(current)
                   and not _deletes_substantive(current))
    rep_is_lint = (rep_changed and _lint_match(rep_n)
                   and not _indent_only(replayed)
                   and not _deletes_substantive(replayed))
    if cur_is_lint and not rep_is_lint:
        return replayed  # current is purely lint → take the refactor
    if rep_is_lint and not cur_is_lint:
        return current   # replayed is purely lint → take current's changes
    return None


def _classify_conflict_shape(unit: ConflictUnit) -> str:
    """Classify the conflict shape from cached features for rule routing.

    Returns one of: ``rewrite_vs_edit``, ``pure_insertion``,
    ``stable_token_edit``, or ``general``. The classification is advisory —
    it only makes the cascade MORE conservative by skipping rules that are
    unsafe for certain shapes (e.g. token_disjoint on rewrite_vs_edit).

    Reads ``conflict_features`` and ``merge_direction`` from
    ``structural_metadata`` — both populated at extraction time.
    """
    feats = unit.structural_metadata.get("conflict_features") or {}
    md = unit.structural_metadata.get("merge_direction") or {}
    imbalance = feats.get("imbalance_ratio", 1.0)
    merge_kind = md.get("kind")
    same_line = feats.get("same_line_overlap", False)
    # rewrite_vs_edit: one side rewrote, the other made a small edit.
    # token_disjoint garbles these because the token splice crosses
    # the rewrite boundary (clickhouse-0024).
    if imbalance > 3.0 and merge_kind == "both_modify":
        return "rewrite_vs_edit"
    # pure_insertion: both sides (or one) added content without modifying base.
    if merge_kind in ("both_add", "one_unchanged") and not same_line:
        return "pure_insertion"
    # stable_token_edit: small balanced conflict where token-level rules
    # are designed to work.
    if same_line and imbalance <= 2.0:
        return "stable_token_edit"
    return "general"


def resolve_structurally(unit: ConflictUnit,
                         declines: "list | None" = None,
                         ) -> StructuralResolution:
    """S30-161a wrapper: the refined-hunk width contract.

    R31-F1: ``declines`` is the optional out-param journal channel
    (the RR30-05 truncation_out idiom) — rule-internal declines that
    would otherwise be silent (the raw splice collision, the
    both-sides-deletion drops) append ``(event, payload)`` pairs for
    the seat to journal; None keeps the pure-function contract.

    The rules below run on the diff3-refined hunk when the extractor
    recorded one, but their output is spliced into the FULL worktree
    marker_span. When the refinement stripped common ground (a narrower
    hunk), ``_refine_with_diff3`` records the ``refined_placement`` frame
    alongside the refined sides — and the rule text is re-embedded in
    that frame here, or the splice drops the common lines (redis-0049's
    assembly line loss). The pairing (narrower sides ⇒ placement) is
    enforced at the recording site; refinement without placement means
    the sides were not stripped, which is width-safe.
    """
    placement = (unit.structural_metadata or {}).get("refined_placement")
    result = _resolve_structurally_core(unit, declines=declines)
    if result.resolved and result.text is not None and placement:
        prefix = placement["prefix"]
        # RF-15: the width contract's ONE implementation (the RR3-12
        # trailing-"" law lives inside the helper) — the LLM seat
        # (RR14-32) calls the same law.
        updates: dict = {
            "text": reembed_in_placement(result.text, placement)}
        if prefix and result.deferred_core_offset is not None:
            # The offset was recorded against the core's unwrapped text;
            # reembed_in_placement joins prefix + core + suffix with "\n"
            # unconditionally (any CRLF '\r' already rides inside len(p)),
            # so each prefix cell shifts the offset by len(p) + 1.
            updates["deferred_core_offset"] = (
                result.deferred_core_offset
                + sum(len(p) + 1 for p in prefix))
        result = replace(result, **updates)
    return result


def _resolve_structurally_core(
        unit: ConflictUnit,
        declines: "list | None" = None) -> StructuralResolution:
    """Attempt the deterministic resolution rules in priority order.

    Returns the first that applies, else an unresolved result. The unit's sides
    are read from ``unit.current.text`` / ``unit.replayed.text`` / ``unit.base.text``,
    preferring the diff3-refined sides (the tight conflict hunk) when available —
    the rules are designed for hunks, not whole files. Without refinement (e.g.
    a whole-file conflict with no diff3 pass), the raw sides are used. No rule
    mutates the unit. See the module docstring for the complete rule list and
    firing order.
    """
    # Prefer diff3-refined sides when available. The conflict extractor runs
    # git merge-file --diff3 to produce the tightest conflict boundaries (the
    # lines git actually marked as conflicting, without the non-conflicting
    # context the worktree markers sometimes include). The rules are designed
    # for hunks — insertion_union, zealous_merge, disjoint_edits all key on
    # line-level diff opcodes, and a whole-file diff is dominated by `replace`
    # opcodes that make their preconditions fail. The refined hunk gives them
    # the clean `insert` opcodes they expect. Same pattern as
    # _try_dependency_version_resolution (which already prefers refined sides).
    refined = unit.refined_sides
    if refined is not None:
        current, base, replayed = refined  # (current, base, replayed)
    else:
        current = unit.current.text or ""
        replayed = unit.replayed.text or ""
        base = unit.base.text or ""
    # Language-aware equivalence (reuse design stage 1): indentation-
    # semantic languages preserve leading whitespace in _normalize.
    _lang = (unit.language or "").strip().lower() or None

    # When the parent conflict has large side-size asymmetry (one side rewrote
    # while the other made a small edit), the union/additive rules can produce
    # Frankenstein merges by keeping both sides' content. Skip them so the LLM
    # gets a chance. (Catches the nlohmann-0020 pattern where entity splitting
    # made each sub-unit look like pure insertion while the parent had 102
    # deleted lines on one side.)
    _skip_union_rules = (unit.structural_metadata or {}).get(
        "parent_has_asymmetry", False)

    # Rule 1: modify/delete — one side deliberately deleted the block and the
    # other side did NOT add anything that the deletion would clobber. The safe
    # resolution is to ACCEPT THE DELETION (emit the deleting side's text, which
    # is empty or near-empty). This is the disambiguation prior work's "silent
    # loss of intent" failure mode calls out: without it, a modify/delete can be
    # wrongly merged to keep dead code the deleting branch cleaned up. Guarded
    # by merge_intent.direction so it fires ONLY on a proven clean deletion
    # (the other side unchanged, or modified-without-additions).
    deleted = _accept_deletion(base, current, replayed)
    if deleted is not None:
        return StructuralResolution(rule="delete_side", text=deleted)

    # Rule 2: identical sides (modulo whitespace) → that side is the merge.
    if _normalize(current, _lang) == _normalize(replayed, _lang):
        # Prefer the non-empty side; if both empty, empty is the resolution.
        text = current if current.strip() else replayed
        return StructuralResolution(rule="identical_sides", text=text)

    # Rule 2.1 (TRIAL-R85, nlohmann-0052 #s0): whitespace-token-
    # equivalent sides — the same tokens in two layouts (a rebot
    # table's compact vs expanded style). A pure side-pick (never a
    # union), so the parent-asymmetry skip does not apply: a picked
    # side cannot Frankenstein. Fires before every union/mechanical
    # rule so the reformat class never costs a model call.
    _wseq = _try_ws_equivalent_sides(current, replayed, lang=_lang)
    if _wseq is not None:
        return StructuralResolution(rule="ws_equivalent_sides", text=_wseq)

    # Rule 2.7: text additive union — non-code files (markdown/prose) whose
    # both sides overwhelmingly added content. CHANGELOG-class merges are
    # additive unions; the line-union scores sim 1.000 on 34/36 tokio
    # CHANGELOG oracles. Fires before any LLM call — the prompts for these
    # whole-file markdown units exceed the endpoint's context and return
    # empty (the sprint-16 empty-response escalations).
    if not _skip_union_rules:
        _txt_union = _try_text_additive_union(unit, current, replayed)
        if _txt_union is not None:
            return StructuralResolution(rule="text_additive_union", text=_txt_union)

    # Rule 2.5: lint-vs-refactor. One side's changes are PURELY mechanical
    # lint (C++ alternative tokens, whitespace, template spacing) and the
    # other side makes a real semantic change. The lint carries no unique
    # intent — take the semantic (refactor) side verbatim. This prevents the
    # Frankenstein merges the LLM produces when it tries to combine old-API
    # code with new-API code (e.g., mixing cursor-based and iterator-based
    # input adapters). Must fire BEFORE one_sided_change (Rule 3): when the
    # refined base is empty (entity-split sub-unit) and the refactor side is
    # also empty (deletion), Rule 3 would take the lint side — the wrong
    # choice. The subsequence check against the full-file base catches this.
    lang = getattr(unit, "language", None)
    # When the refined base is empty (entity-split sub-unit where the entity
    # didn't exist in base), fall back progressively: first unit.base.text
    # (full-file base for non-split units), then original_worktree_text (the
    # full file WITH conflict markers). When using original_worktree_text,
    # STRIP the conflict marker regions first — their content is from the
    # sides being compared, not from the base file. Including marker content
    # would make both sides' text appear as subsequences of the "base",
    # causing false-positive lint classification (e.g., protobuf-0034: the
    # replayed side's new functions appeared in the markers → classified as
    # lint → rule took the empty current side → functions lost).
    lint_base = (
        base if base.strip()
        else (unit.base.text or "")
    )
    if not lint_base.strip():
        from capybase.adapters.parsers import is_marker_line
        _raw = getattr(unit, "original_worktree_text", "") or ""
        _lines = []
        _in_marker = False
        for _ml in _raw.split("\n"):
            _marker = is_marker_line(_ml)
            if _marker == "<<<<<<<":
                _in_marker = True
                continue
            if _marker == ">>>>>>>":
                _in_marker = False
                continue
            if _in_marker:
                continue
            _lines.append(_ml)
        lint_base = "\n".join(_lines)
    lint_res = _try_lint_vs_refactor(lint_base, current, replayed, lang=lang)
    if lint_res is not None:
        # lint_res is the SEMANTIC side taken verbatim; the other side is pure
        # lint. Verbatim drops the lint branch's intent — its project-wide
        # token migration (and→&&, NULL→nullptr) is undone in the merged
        # file. When the lint side's substitutions are detectable — the
        # file-level analysis already validated the aggregate, or the same
        # transform appears ≥5× in this unit's lint side — apply them to the
        # taken side instead: word-boundary, semantics-preserving. Falls
        # back to verbatim when nothing is detectable.
        transforms = list(
            (unit.structural_metadata or {}).get(
                "file_level_lint_transforms") or []
        )
        if not transforms:
            lint_side = replayed if lint_res is current else current
            bt = _tokenize_with_macros(lint_base)
            lt = _tokenize_with_macros(lint_side)
            raw_ops = [
                (i1, i2, lt[j1:j2])
                for tag, i1, i2, j1, j2 in line_matcher(bt, lt).get_opcodes()
                if tag != "equal"
            ]
            from collections import Counter as _Counter_lv
            _counts = _Counter_lv(_detect_lint_transforms_from_ops(
                raw_ops, bt))
            transforms = [
                t for t, c in _counts.items() if c >= _LINT_TRANSFORM_MIN_FREQ
            ]
        if transforms:
            applied = _apply_lint_transforms(lint_res, transforms)
            if applied != lint_res:
                return StructuralResolution(rule="lint_transform", text=applied)
        return StructuralResolution(rule="lint_vs_refactor", text=lint_res)

    # Rule 3: one-sided change. Only one side diverged from base → take it.
    cur_changed = _normalize(current, _lang) != _normalize(base, _lang)
    rep_changed = _normalize(replayed, _lang) != _normalize(base, _lang)
    if cur_changed and not rep_changed:
        # Current diverged, replayed conceded to base → but current may have
        # legitimately built on base; emit current.
        return StructuralResolution(rule="one_sided_change", text=current)
    if rep_changed and not cur_changed:
        return StructuralResolution(rule="one_sided_change", text=replayed)

    # NOTE: Rule 3.6 (move_transplant) was REMOVED (RR-N-06). It returned
    # the mover's text wholesale — the editor's entire diff was silently
    # dropped (the S20.8 admission, recorded in _detect_move_edit_shape's
    # docstring), and the trigger only checked that the mover prepended
    # >= 6 lines with base's first 10 verbatim below; it never looked at
    # what the editor changed. The cascade gate (both sides changed) plus
    # the verbatim-block requirement meant NO firing was correct — every
    # one dropped a non-empty editor diff, unverified (the drop reads as
    # a warning at most; structural candidates have no retry loop). The
    # transplant engine was rejected (S30-139, the flag law), so the rule
    # is retired, not scoped: these shapes fall to insertion_within_
    # deletion / disjoint_edits / zealous_merge / the entity-level rules,
    # which carry both sides or defer to the LLM. _detect_move_edit_shape
    # (journal-only) stays to inform a future engine decision.

    # Sprint-22 P4: insertion-inside-deletion salvage — one side deleted
    # a block, the other inserted self-contained lines inside it. The
    # deletion is honored; the insertion survives at the deletion site
    # (flask-0006: a 21-line import cleanup + a 1-line import addition
    # inside the deleted region — deterministic, no invented content).
    if cur_changed and rep_changed:
        salvaged = _try_insertion_within_deletion(
            base, current, replayed, lang=_lang)
        if salvaged is not None:
            return StructuralResolution(
                rule="insertion_within_deletion", text=salvaged)

    # Rule 4: both changed, but on disjoint line ranges → merge both edits.
    # If the changed-line sets (vs base) don't intersect, the edits don't
    # conflict at line granularity and we can combine them safely.
    if cur_changed and rep_changed:
        merged = _try_disjoint_merge(base, current, replayed)
        if merged is not None and not _identifier_inconsistent(
                base, current, replayed, merged,
                getattr(unit, "language", None)):
            # RR57-23: disjoint line ranges are precisely where a
            # rename (the def line) and an added/modified use (a
            # different line) land on DIFFERENT sides — the everyday
            # orphan shape. The RR53-08 gate is mandatory for
            # compositions; the line-range composers now honor it.
            return StructuralResolution(rule="disjoint_edits", text=merged)

        # Rule 5: zealous per-base-line 3-way merge. Stronger than
        # disjoint_edits — also resolves overlaps that are agreed (both made the
        # same change) or one-sided (one side conceded a sub-region the other
        # touched). Returns None on any genuine two-sided disagreement or
        # ambiguous pure insertion, so the LLM handles it.
        merged = _try_zealous_merge(base, current, replayed)
        if merged is not None and not _identifier_inconsistent(
                base, current, replayed, merged,
                getattr(unit, "language", None)):
            # RR57-23: the zealous composer joins the family — the
            # gate declines orphan-carrying merges into the LLM.
            return StructuralResolution(rule="zealous_merge", text=merged)

        # Rule 6: entity-level disjoint resolution (Weave/Aura).
        # The line-granular rules above correctly DECLINE when both sides insert
        # DISTINCT entities at the same base line (git sees two insertions at one
        # point → conflict; zealous sees a two-sided insertion → ambiguous → give
        # up). But at ENTITY granularity these are non-conflicting: each side
        # added a different method/class to the same container. Different
        # (kind, name) identities → no overlap → safe to merge both. This is the
        # single most common real-world conflict that line-level merging cannot
        # resolve deterministically. Declines the moment two sides touch the
        # SAME entity (a genuine intra-entity conflict → existing resolvers).
        # The both-sides-deletion census is SUCCESS-ONLY (the channel
        # promises what an ACCEPTED resolution performed): the entity
        # walk stages its census beside the merge it returns, and this
        # dispatch promotes it only past the identifier gate below — a
        # gate-declined merge journals nothing.
        staged: list = []
        merged = _try_entity_disjoint(unit, declines=staged)
        if merged is not None and not _identifier_inconsistent(
                base, current, replayed, merged,
                getattr(unit, "language", None)):
            # RR57-11: the identifier-consistency gate every sibling
            # ladder honors — the carver behind entity extraction can
            # tear a C-style for-loop into pseudo-field/pseudo-function
            # fragments and the compositor CERTIFIES the mangle (the
            # renamed induction var orphaning the body's uses); the
            # gate fires on exactly such texts. Declines fall through
            # to the later rules (the LLM sees both sides).
            if declines is not None:
                declines.extend(staged)
            return StructuralResolution(rule="entity_disjoint", text=merged)

        # Rule 6b: refactoring-aware composition (RefMerge). Fires
        # when entity_disjoint DECLINED on overlap, but the overlap is entirely a
        # clean rename-vs-body-modify partition: one side renamed an entity (pure
        # header change, body content identical to base), the other modified its
        # body (header line identical to base, body content changed). Composing
        # the renamer's header with the modifier's body preserves BOTH intents.
        # Declines the moment any overlapping pair isn't a clean partition (both
        # modified the body, both renamed differently, a signature change, …).
        staged: list = []
        merged = _try_refactoring_aware_merge(unit, declines=staged)
        if merged is not None and not _identifier_inconsistent(
                base, current, replayed, merged,
                getattr(unit, "language", None)):
            # RR57-11: Rule 6b joins 6 in honoring the identifier
            # gate — an ungated certification here ships the same
            # orphan-carrying mangle the sibling ladders decline.
            if declines is not None:
                declines.extend(staged)
            return StructuralResolution(rule="refactoring_aware_merge", text=merged)

        # Rule 7: token-level disjoint resolution (Summer, layer 3).
        # Runs AFTER entity resolution so multi-entity conflicts (renames, adds)
        # are handled at the coarser, identity-aware entity granularity first.
        # Token-disjoint then catches the intra-line case the line/entity rules
        # provably can't reach: two sides change DIFFERENT TOKENS on the SAME
        # line (a value bump + a constant rename on one assignment; two signature
        # edits at different positions). Token granularity recognizes these as
        # disjoint and splices both edits in. Scoped to small conflicts (a line
        # budget) so reconstruction stays local. Declines on any token overlap
        # or ambiguous pure-insertion anchors.
        #
        # Shape router: skip token_disjoint on rewrite_vs_edit shapes — the
        # token splice crosses the rewrite boundary, producing garbled output
        # (clickhouse-0024). The LLM gets this shape instead.
        _shape = _classify_conflict_shape(unit)
        if _shape != "rewrite_vs_edit":
            merged = _try_token_disjoint(
                base, current, replayed, declines=declines)
            if merged is not None and not _identifier_inconsistent(
                    base, current, replayed, merged,
                    getattr(unit, "language", None)):
                # RR53-08: a composition referencing a name one side
                # renamed away declines here — fall through (the LLM
                # sees both sides), never a certified orphan.
                return StructuralResolution(rule="token_disjoint", text=merged)

        # Mechanical re-application: when token_disjoint DECLINED because the
        # spans overlap, but one side's changes are purely small mechanical
        # substitutions (API rename, operator keyword lint) and the other side
        # is a wholesale rewrite, take the rewriter's text and re-apply the
        # mechanical substitutions where the base-token anchors survive.
        # Also gated by the shape router — mechanical_reapply is unsafe on
        # rewrite_vs_edit (the substitution anchors may not survive the rewrite).
        if _shape != "rewrite_vs_edit":
            merged = _try_mechanical_reapply_merge(
                base, current, replayed, declines=declines,
                lang=getattr(unit, "language", None))
            if merged is not None and not _identifier_inconsistent(
                    base, current, replayed, merged,
                    getattr(unit, "language", None)):
                # RR53-08: same law as token_disjoint above — the
                # reapplication composes onto the rewrite's lines and
                # can orphan the mechanical side's names.
                return StructuralResolution(rule="mechanical_reapply_merge", text=merged)

        # Rule 8 (LATE FALLBACK): fragment-superset union (TRIAL-R80,
        # serde-0040's unit 9). Sits AFTER every composition above so
        # it never shadows a rule that fires — it owns exactly the
        # shape everything else declines: one side is pure insertions
        # over base (a verbatim superset), the other modified base
        # preserving its line count. NOT gated by the shape router —
        # the rewrite_vs_edit skip exists because TOKEN splices cross
        # rewrite boundaries (clickhouse-0024); this rule inserts
        # whole lines at base anchors into a line-count-preserving
        # modification, safe on exactly the shapes that skip guards.
        # The live miss: a 2-line signature fragment routed
        # rewrite_vs_edit by the imbalance heuristic — token_disjoint
        # rightly skipped, nothing else fired, and the model burned
        # its budget on a block-contract-violating body. The oracle's
        # answer here is mechanical; this rule costs no model call.
        merged = _try_fragment_superset_merge(
            base, current, replayed, declines=declines)
        if merged is not None and not _identifier_inconsistent(
                base, current, replayed, merged,
                getattr(unit, "language", None)):
            return StructuralResolution(
                rule="fragment_superset_merge", text=merged)

        # File-level lint transform: when the FILE-level analysis detected a
        # lint pass (e.g. 17 and→&& changes across 6 regions), apply the
        # transforms to whichever side is NOT the lint side. This fires even
        # when no single unit has enough changes to meet the per-unit frequency
        # threshold (5). Unlike token_disjoint/mechanical_reapply, lint_transform
        # is SAFE on rewrite_vs_edit — it takes the refactor side as-is and
        # applies known-safe word-boundary substitutions; it never crosses the
        # rewrite boundary.
        file_transforms = (unit.structural_metadata or {}).get(
            "file_level_lint_transforms")
        if file_transforms:
            linted = _try_file_level_lint(base, current, replayed, file_transforms)
            if linted is not None:
                return StructuralResolution(rule="lint_transform", text=linted)

        # Lint transform (per-unit): when mechanical_reapply declined because
        # base anchors didn't survive the refactor, try applying known-safe lint
        # substitutions (NULL→nullptr, and→&&, etc.) directly to the refactor
        # side's text. NOT gated by the shape router — unlike token_disjoint
        # and mechanical_reapply, lint_transform does NOT cross the rewrite
        # boundary; it takes the refactor text as-is and applies word-boundary
        # substitutions. It is exactly the rule designed for rewrite_vs_edit.
        linted = _try_lint_transform(base, current, replayed)
        if linted is not None:
            return StructuralResolution(rule="lint_transform", text=linted)

        # Prose value-resolution: both sides edited the SAME prose line
        # differently (a version-string bump, a changelog header, a date). Every
        # code-shaped rule above declines (no entities, same-line two-sided
        # edit); the LLM struggles on these. Takes the lexicographically-later
        # value (the 'newer version' heuristic). Conservative: fires only on
        # non-code languages (markdown/text/yaml) AND small, single-value-diff
        # conflicts.
        merged = _try_text_value_resolution(unit)
        if merged is not None:
            return StructuralResolution(rule="text_value_resolution", text=merged)

        # Dependency version-resolution: the TOML counterpart to the prose rule
        # above. Fires on the brace-bearing `name = { version = "X" }` shape the
        # prose rule's gates exclude — dependency version literals in Cargo.toml
        # or a fenced-TOML block in a README. Takes the semver-greater version.
        merged = _try_dependency_version_resolution(unit)
        if merged is not None:
            return StructuralResolution(rule="dependency_version_resolution", text=merged)

        # Easy-merge unions. Every rule above DELIBERATELY declines pure
        # insertions/appends (their relative order is ambiguous). These rules
        # resolve the common "both sides appended distinct items" shapes with an
        # opinionated, deterministic ordering (current-appends first, then
        # replayed-appends). The merge is still validated before it's applied,
        # so an ordering that produces invalid code falls through to the LLM —
        # the policy can be opinionated without being unsafe.
        # Skip union rules when the parent conflict has large side-size asymmetry
        # (one side rewrote while the other made a small edit) — the union would
        # keep both sides' content, producing a Frankenstein merge.
        if not _skip_union_rules:
            merged = _try_list_union(base, current, replayed)
            if merged is not None:
                return StructuralResolution(rule="list_union", text=merged)
            merged = _try_dict_union(base, current, replayed)
            if merged is not None:
                return StructuralResolution(rule="dict_union", text=merged)
            merged = _try_brace_union(base, current, replayed)
            if merged is not None:
                return StructuralResolution(rule="brace_union", text=merged)
            merged = _try_insertion_union(base, current, replayed)
            if merged is not None:
                return StructuralResolution(rule="insertion_union", text=merged)
            # Convergent-addition merge: when both sides independently added the
            # same content (overlapping adds), keep one copy + append unique extras.
            # Covers the both_add shape where additions overlap but aren't disjoint.
            merged = _try_convergent_addition_merge(
                base, current, replayed, language=unit.language)
            if merged is not None:
                return StructuralResolution(rule="convergent_addition_merge", text=merged)
            merged = _try_directive_union(unit)
            if merged is not None:
                return StructuralResolution(rule="directive_union", text=merged)

        # Partial-disjoint merge (last-resort deterministic): when ALL rules
        # above declined due to a small overlap (1-3 base lines both sides
        # changed), decompose the conflict into deterministic tails + a tiny
        # core. The disjoint tails resolve without an LLM call; the core gets
        # a conservative default validated by Phase B. This is the
        # highest-leverage rule for real C++ conflicts where both sides modify
        # a shared signature but add different code. Runs LAST so the more
        # specific rules (insertion_union, token_disjoint, etc.) get priority.
        #
        # Depth cap: the orchestrator resolves a deferred core through the
        # FULL cascade, which lands here again. Past two levels the
        # decomposition has stopped paying for itself (and misaligned shapes
        # can fixpoint) — decline and let the portfolio/SBCR/LLM finish.
        if _deferred_core_depth(unit) < 2:
            merged = _try_partial_disjoint_merge(
                base, current, replayed,
                lang=getattr(unit, "language", None))
            if merged is not None:
                if isinstance(merged, StructuralResolution):
                    # The deferred-core path returns a StructuralResolution directly
                    # (with deferred_core set). Pass it through without re-wrapping.
                    return merged
                return StructuralResolution(rule="partial_disjoint_merge", text=merged)

    # Rule N: generalized mini-conflict extraction. If all rules above declined,
    # try to shrink the conflict to its ambiguous core by resolving provably
    # deterministic regions (identical lines, one-sided changes, agreed
    # deletions). If the entire conflict is deterministic, accept it without
    # the LLM. If a core remains, emit a deferred_core for the LLM.
    if _deferred_core_depth(unit) < 2:
        mini = _try_generalized_mini_conflict(
            base, current, replayed, lang=getattr(unit, "language", None))
        if mini is not None:
            return mini

    return StructuralResolution(rule=None, text=None)


def _deferred_core_depth(unit: ConflictUnit) -> int:
    """How many deferred-core levels deep this unit already is (0 = top)."""
    try:
        return int((unit.structural_metadata or {}).get(
            "deferred_core_depth", 0) or 0)
    except (TypeError, ValueError):
        return 0


_TRIVIAL_SAFE_RULES = frozenset({
    "delete_side", "identical_sides", "one_sided_change",
})


def deterministically_mergeable(unit: ConflictUnit) -> bool:
    """Whether the structural resolver can merge ``unit`` with zero LLM calls.

    A pure feasibility probe: runs :func:`resolve_structurally` and reports
    whether it produced a COMPLETE resolution, WITHOUT committing to it.
    Used by :mod:`classifier` to mark union-combine / one-sided / identical
    conflicts ``trivial`` (they need no model judgment) and available to any
    caller that wants to ask "can this skip the LLM?" cheaply.

    A partial resolution with a DEFERRED CORE does not count: the contested
    lines still need an LLM call (partial_disjoint_merge's split mode), so
    routing such units to the cheap path would starve them.

    RR57-27: trivial must mean PROVABLY SAFE, not merely resolved —
    the composition rules (entity_disjoint, disjoint_edits,
    zealous_merge, refactoring_aware_merge, ...) are certified only
    after the full validation pipeline; a feasibility probe with no
    gate and no verify must not route them to the no-LLM band
    (the trivial band never escalates, so a certified-but-mangled
    resolution would ride the cheap path with zero LLM scrutiny).
    Only the side-selection rules qualify.
    """
    res = resolve_structurally(unit)
    if not res.resolved or res.deferred_core is not None:
        return False
    return getattr(res, "rule", None) in _TRIVIAL_SAFE_RULES


def _accept_deletion(base: str, current: str, replayed: str) -> str | None:
    """Accept a deliberate deletion when one side cleanly deleted the block.

    Returns the deleting side's text (empty or near-empty) when:
    - one side is classified ``deleted`` (removed base content, added nothing), and
    - the OTHER side added nothing that the deletion would clobber — i.e. it is
      ``unchanged`` (kept base verbatim) OR ``deleted`` (both deleted, no
      ambiguity) OR a ``modified`` side whose changes are pure deletions too.

    Returns None (decline → next rule) when the non-deleting side ADDED or
    modified-with-additions content: in that case accepting the deletion could
    drop a real change the other branch introduced, so the LLM must judge.

    This is prior work's "silent loss of intent" guard: without it, a
    modify/delete can be wrongly merged to keep dead code the deleting branch
    cleaned up. Like every structural rule the result still runs the full
    validation pipeline before acceptance, so a wrong guess is discarded.
    """
    d = direction(base, current, replayed)
    who = d.deleting_side
    if who is None:
        return None
    deleter = current if who == "current" else replayed
    keeper = replayed if who == "current" else current
    # The keeper must not have added anything. ``unchanged`` and ``deleted``
    # both qualify (kept base, or also deleted). A ``modified`` keeper qualifies
    # only if its diff vs base is net-deletional (it dropped lines too, added
    # none) — checked via classify_side's contract: 'deleted' is the only pure-
    # net-deletion classification; 'modified' adds content, so it does NOT
    # qualify. 'added' never qualifies.
    keeper_kind = classify_side(base, keeper)
    if keeper_kind in ("unchanged", "deleted"):
        return deleter
    # Relaxation: a "modified" keeper with very minor changes (≤2 changed
    # lines) can be superseded by a substantial deletion (≥5 base lines
    # removed). The deletion is the dominant intent — the keeper's minor
    # tweak (e.g., a 1-line #if rename) is collateral that the deleting
    # branch already accounted for. Without this, a tiny rename blocks
    # a large cleanup, forcing the LLM path and often a resurrection
    # SAFE_STOP (protobuf-0053: current changed _WIN32→_MSC_VER, replayed
    # deleted the whole 23-line include block).
    if keeper_kind == "modified":
        _base_l = base.splitlines()
        _keep_l = keeper.splitlines()
        _n_changed = sum(
            max(i2 - i1, j2 - j1)
            for tag, i1, i2, j1, j2
            in line_matcher(_base_l, _keep_l).get_opcodes()
            if tag != "equal"
        )
        # RR26-19 residual: the relaxation is for a keeper that
        # REWROTE something (a replace — protobuf-0053's 1-line
        # _WIN32→_MSC_VER rename collateral to a 23-line cleanup).
        # A keeper that only APPENDED (dropped zero base lines) is
        # the insertion_within_deletion shape — the finer ladder rung
        # that keeps the deletion AND rescues the self-contained
        # insertion (flask-0006); this coarse rule must not swallow
        # it now that substantive-base appends classify "modified".
        _n_dropped = sum(
            i2 - i1
            for tag, i1, i2, j1, j2
            in line_matcher(_base_l, _keep_l).get_opcodes()
            if tag in ("delete", "replace"))
        _n_deleted = len(_base_l) - len(deleter.splitlines())
        if (_n_changed <= 2 and _n_deleted >= 5
                and _n_dropped > 0):
            # RR57-54: the relaxation is SPAN-AWARE — the keeper's
            # changed base lines must lie INSIDE the deleter's
            # deleted span (the protobuf-0053 calibration: the
            # rename collateral to the deleted block). A keeper edit
            # ADJACENT to the deleted region — exactly the geometry
            # git conflicts on — is a real change the deletion would
            # silently drop; decline to the finer rungs
            # (disjoint_edits composes both intents) or the LLM.
            _keep_ops = line_matcher(_base_l, _keep_l).get_opcodes()
            _keeper_changed = set()
            for tag, i1, i2, j1, j2 in _keep_ops:
                if tag != "equal":
                    _keeper_changed.update(range(i1, i2))
            _del_ops = line_matcher(
                _base_l, deleter.splitlines()).get_opcodes()
            _del_spans = set()
            for tag, i1, i2, j1, j2 in _del_ops:
                if tag in ("delete", "replace"):
                    _del_spans.update(range(i1, i2))
            if _keeper_changed and _keeper_changed <= _del_spans:
                return deleter
    return None


def _restore_trailing_newline(merged: str | None, base: str, current: str, replayed: str) -> str | None:
    """Re-append a trailing newline lost by the terminator-cell pop.

    The line-based rules (disjoint, zealous) split on ``"\\n"`` and pop the
    terminator cell before diffing (RR39-24: cells keep their own ``\\r`` — a
    CRLF region merges CRLF, unlike the splitlines() that silently rewrote
    every ending to LF), so a result rebuilt with ``"\\n".join`` loses the
    trailing newline present in the sides. Restoring it (when base,
    current, AND replayed all end with ``"\\n"`` and the merged result
    doesn't) keeps the spliced output from joining its last line to the
    following conflict marker. ``_try_insertion_union`` keeps its own
    terminator cell and is unaffected, so it need not call this.
    """
    if not merged or merged.endswith("\n"):
        return merged
    # RR16-55: the newline rides when base had it (inherited) OR both
    # sides ADDED it (both branches made the same EOF-hygiene fix —
    # editors append it on save; the merged result must carry the
    # agreement, else the last line fuses with the next conflict
    # marker). One side alone adding it stays unrestored (a single
    # side's intent is ambiguous).
    if base.endswith("\n") or (current.endswith("\n")
                               and replayed.endswith("\n")):
        # RR39-24: the file's OWN terminator convention — a CRLF file
        # re-gains CRLF, not a bare LF (mixed endings in the spliced
        # region = diff noise on every later reader). A last cell that
        # already carries its \r re-gains only the LF.
        if merged.endswith("\r"):
            return merged + "\n"
        return merged + (
            "\r\n" if (base.endswith("\r\n")
                       or (current.endswith("\r\n")
                           and replayed.endswith("\r\n")))
            else "\n")
    return merged


def _split_cells_pop_terminator(text: str) -> list[str]:
    """``split("\\n")`` cells with the trailing terminator cell popped.

    RR39-24: the disjoint/zealous rules' split — cells keep their own
    ``\\r`` (a CRLF line's cell ends ``\\r``; the merged region keeps
    its endings byte-exact), and the phantom terminator cell is popped
    so the diff sees exactly the non-terminator lines splitlines()
    saw (for separator-free text; \f stays INSIDE its cell here —
    the physical-axis law). The rejoin restores the terminator via
    ``_restore_trailing_newline``.
    """
    cells = text.split("\n")
    if cells and cells[-1] == "":
        cells.pop()
    return cells


def _try_disjoint_merge(base: str, current: str, replayed: str) -> str | None:
    """Merge two divergent sides when their edits touch disjoint base lines.

    Computes base→current and base→replayed line diffs. If the sets of base lines
    each side modified are disjoint, applies both edits to base in one pass —
    neither edit can clobber the other. Returns None if the edits overlap (a real
    conflict the LLM must handle) or if the reconstruction is ambiguous.
    """
    base_lines = _split_cells_pop_terminator(base)
    cur_lines = _split_cells_pop_terminator(current)
    rep_lines = _split_cells_pop_terminator(replayed)

    # Map each side's changes onto BASE line indices to test for overlap.
    cur_base_changed = _base_changed_lines(base_lines, cur_lines)
    rep_base_changed = _base_changed_lines(base_lines, rep_lines)
    if not cur_base_changed or not rep_base_changed:
        return None
    if cur_base_changed & rep_base_changed:
        return None  # overlapping edits → real conflict, defer to LLM
    # Modify/delete blind spot: a line one side DELETES that the other side
    # KEPT (unchanged) is a genuine modify/delete conflict, but the changed-set
    # overlap test misses it (the kept line is an ``equal`` opcode, not in the
    # other side's changed set, so the sets look disjoint). Without this guard
    # the merge applies the deletion and silently drops the kept line. Decline
    # so the conflict escalates (mirrors ``_accept_deletion``'s modify/delete
    # guard, which ``disjoint_edits`` otherwise bypassed). The census counts
    # REMOVED lines, not bare delete opcodes — difflib coalesces "modify line
    # + delete line" into one REPLACE, and a deletion hidden there is as
    # silently dropped as a standalone one (the mechanical-reapply rule
    # reads the same wide predicate).
    cur_deleted = _base_removed_lines(base_lines, cur_lines)
    rep_deleted = _base_removed_lines(base_lines, rep_lines)
    # A line current deleted that replayed did NOT touch (kept) → conflict.
    if cur_deleted - rep_base_changed:
        return None
    if rep_deleted - cur_base_changed:
        return None

    # Decline if either side has a pure insertion (a new line with no base
    # anchor). _merge_disjoint_regions silently drops pure insertions, which
    # means a side's addition would be lost. The entity-level rules
    # (entity_disjoint, insertion_union) handle insertions correctly, so
    # defer to them.
    cur_has_insert = _has_pure_insertion(base_lines, cur_lines)
    rep_has_insert = _has_pure_insertion(base_lines, rep_lines)
    if cur_has_insert or rep_has_insert:
        return None

    # Non-overlapping: apply both edits to base. Build a merged line list by
    # walking base and substituting each side's replacement regions.
    merged = _merge_disjoint_regions(base_lines, cur_lines, rep_lines,
                                     cur_base_changed, rep_base_changed)
    return _restore_trailing_newline(merged, base, current, replayed)


def _base_changed_lines(base: list[str], other: list[str]) -> set[int]:
    """Base line indices (0-based) that ``other`` modifies (replace/delete/insert
    affecting that base line). Used to test whether two sides' edits overlap."""
    changed: set[int] = set()
    matcher = line_matcher(base, other)
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        # i-indices are into base; mark the affected base range.
        changed.update(range(i1, i2))
    return changed


def _try_insertion_within_deletion(
    base: str, current: str, replayed: str,
    *, min_deletion_lines: int = 5, lang: "str | None" = None,
) -> str | None:
    """Sprint-22 P4: deterministic salvage for insertion-inside-deletion.

    When one side DELETED a contiguous block (pure deletion, no
    additions) and the other side INSERTED lines strictly inside that
    block's base span, the correct merge honors the deletion. The
    inserted lines' fate depends on whether they reference content
    from the deleted region:

    - If the inserted lines are self-contained (no reference to names
      defined in the deleted block): re-insert them at the deletion
      site — the deleting side accepted the surrounding context, and
      the inserting side's addition can stand alone.
    - If they reference deleted content: decline (the addition depends
      on code the other side removed — the LLM or escalation handles
      this genuinely ambiguous shape).

    RR-N-24 — THE PER-BLOCK LAW: an insertion is capturable only when
    its anchor belongs to ONE CONTIGUOUS deletion block (block_start
    <= anchor <= block_end — an anchor at the block's start sits
    immediately before its first deleted line, and the splice lands
    exactly there). The old min/max ZONE spanned the surviving gaps
    between separate blocks and spliced every capture at the ZONE's
    start — an insertion inside the second block landed beside
    unrelated code above the intervening survivors. An anchor between
    two surviving lines (a gap anchor), or outside the deletions
    altogether, declines the whole orientation: hoisting it would
    misplace it, and splicing past it would silently drop it — the
    shape exceeds this rule's contract, and the LLM handles it.

    Returns the resolved text, or None to decline.
    """
    import difflib as _dl

    bl = _split_cells_pop_terminator(base or "")
    if len(bl) < min_deletion_lines:
        return None

    for deleter_label, deleter_text, inserter_text in (
            ("current", current, replayed),
            ("replayed", replayed, current)):
        # RR39-24 carry (the review pass): cells keep their own \r —
        # the splitlines form rewrote the salvage's endings whole-file
        # LF under an accepted deterministic resolve.
        dl_ = _split_cells_pop_terminator(deleter_text or "")
        il = _split_cells_pop_terminator(inserter_text or "")

        # Wholesale-deletion guard: an EMPTY deleter means the entire
        # file/region was deleted (the AU/UA modify/delete whole-file
        # shape). That is block-capture's keep-vs-delete domain — the
        # model must adjudicate keeper-vs-deleter, not a deterministic
        # salvage. P4 is for a deletion BLOCK inside a surviving file.
        if not (deleter_text or "").strip():
            continue

        # Purity guard (s22 gate fallout): this salvage is for a side that
        # ONLY inserted. If the inserter also replaced or deleted base lines
        # (a MODIFIER — the modify/delete whole-file shape), the resolution
        # below would silently drop those changes; decline so block-capture
        # (keeper-vs-deleter, model-adjudicated) handles the shape instead.
        inserter_ops = _dl.SequenceMatcher(
            None, bl, il, autojunk=False).get_opcodes()
        if any(tag not in ("equal", "insert") for tag, *_ in inserter_ops):
            continue

        # Deleter purity guard: symmetric with the inserter guard above.
        # _deleter_pos maps base->deleter positions assuming delete-only
        # arithmetic; a deleter that also inserted or replaced lines would
        # shift the splice position before surviving neighbors.
        deleter_ops = _dl.SequenceMatcher(
            None, bl, dl_, autojunk=False).get_opcodes()
        if any(tag not in ("equal", "delete") for tag, *_ in deleter_ops):
            continue

        # The CONTIGUOUS deletion blocks (RR-N-24: each block is its
        # own capture zone — the old min/max zone spanned the surviving
        # gaps between blocks and hoisted insertions to the first
        # block's start). The size gate stays SUMMED across blocks
        # (the shape's total deletion magnitude).
        del_ops = [
            (i1, i2) for tag, i1, i2, _, _ in deleter_ops
            if tag == "delete"]
        if not del_ops:
            continue
        total_deleted = sum(i2 - i1 for i1, i2 in del_ops)
        if total_deleted < min_deletion_lines:
            continue

        # Capture: every insert opcode must belong to ONE block —
        # anchor in [b1, b2] (an anchor AT the block's start sits
        # immediately before its first deleted line; the splice lands
        # exactly at that position — the canonical flask-0006 shape,
        # where the inserter adds an import right where the deleted
        # import run resumes around a surviving line). An anchor
        # BETWEEN surviving lines (a gap anchor) or outside the
        # deletions declines the orientation: hoisting it would
        # misplace it (the old zone splice) and splicing past it
        # would silently drop it.
        ins_by_block: dict[int, list[str]] = {}
        for tag, i1, i2, j1, j2 in inserter_ops:
            if tag != "insert":
                continue
            owner = next(
                (k for k, (b1, b2) in enumerate(del_ops)
                 if b1 <= i1 <= b2), None)
            if owner is None:
                ins_by_block = None
                break
            ins_by_block.setdefault(owner, []).extend(il[j1:j2])
        if not ins_by_block:
            continue

        # The deleted region for the name-reference check: the exact
        # block slices (the old zone slice also swallowed the
        # surviving gap lines; the surviving-filter compensated, but
        # the exact slices make the check honest by construction).
        deleted_block = "\n".join(
            ln for (i1, i2) in del_ops for ln in bl[i1:i2])
        deleted_only = [ln for (i1, i2) in del_ops for ln in bl[i1:i2]]

        # Check whether the inserted lines reference any identifier
        # defined in the deleted block
        # RR57-57: the SIX-KEYWORD regex is gone — names bound by
        # ASSIGNMENT (`cfg_c = init_c()`), let/val/fn/type/enum/trait
        # in the deleted block were invisible to the decline and the
        # salvage shipped references bound nowhere (py_compile-green,
        # runtime NameError). _binding_names is the in-file extractor
        # that already covers every binding class (blank-first, per
        # the RR55-05 phantom-binding law).
        from capybase.adapters.structural import (
            _blank_text_strings as _bts_p4, _blank_comments as _bc_p4)
        # the union: _binding_names for the ASSIGNMENT class + the
        # declaration keywords (the old six, plus the binding
        # keywords the report named — let/val/fn/type/enum/trait/
        # interface/impl; class coverage _binding_names lacks). BOTH
        # legs read the SAME blanked block — the blankers ride the
        # unit's language (the no-language default is Family B, `#`
        # comments), so on a C-family unit a declaration commented out
        # in a /* */ block is not a binding for either leg. The regex
        # on the RAW block minted the phantom name and over-declined
        # the salvage.
        _blanked_block = _bc_p4(_bts_p4(deleted_block), lang)
        deleted_names = _binding_names(_blanked_block) | set(
            re.findall(
                r"(?:def|class|function|struct|import|from|fn|let|val"
                r"|type|enum|trait|interface|impl)\s+([A-Za-z_]\w*)",
                _blanked_block))
        # Only check names that were actually DELETED (not the survivors
        # the deleter kept — a reference to a surviving import is fine)
        surviving = set(dl_)  # lines the deleter kept
        actually_deleted_names = {
            n for n in deleted_names
            if any(n in ln for ln in deleted_only
                   if ln not in surviving)}
        # The insertion is read BLANKED once and both legs ride the
        # blanked text: strings and comments mint neither bindings nor
        # references, the law the deleted side's two legs already honor.
        # (The reference leg below read the RAW text, so a name
        # mentioned only inside a string or a comment of the insertion
        # declined a salvage that depends on nothing deleted — an
        # over-decline, to the model.)
        inserted_text = _bc_p4(_bts_p4("\n".join(
            ln for lines in ins_by_block.values() for ln in lines)), lang)
        # RR57-57 corollary: names the INSERTION itself binds are
        # self-contained — its own def/class name and its own
        # parameters (`self` on every inserted method) are not
        # references to the deleted block's bindings.
        inserted_own = _binding_names(inserted_text)
        for name in actually_deleted_names - inserted_own:
            # RR4-21: WORD-BOUNDARY reference check — the raw substring
            # test declined on any textual containment (a deleted 'get'
            # colliding with 'widget', an 'id' with 'identity'), sending
            # benign merges to the LLM. A dotted reference (obj.get)
            # still matches: \b holds after the dot.
            if re.search(rf"\b{re.escape(name)}\b", inserted_text):
                return None  # the insertion depends on deleted content

        # Resolution: the deleting side's text (deletion honored), each
        # captured group re-inserted at ITS OWN block's site in the
        # deleter's line space (a block's deleter position is its base
        # start minus the deletions before it — the base and deleter
        # indices diverge after the first block).
        def _deleter_pos(b1: int) -> int:
            return b1 - sum(
                i2 - i1 for (i1, i2) in del_ops if i2 <= b1)

        splices = sorted(
            (_deleter_pos(del_ops[k][0]), lines)
            for k, lines in ins_by_block.items())
        result_lines: list[str] = []
        pos = 0
        for spos, lines in splices:
            result_lines.extend(dl_[pos:spos])
            result_lines.extend(lines)
            pos = spos
        result_lines.extend(dl_[pos:])
        return _restore_trailing_newline(
            "\n".join(result_lines), base, current, replayed)

    return None


def _detect_move_edit_shape(
    base: str, current: str, replayed: str,
    *, min_block_lines: int = 6, verbatim_threshold: float = 0.70,
) -> dict | None:
    """Sprint-20 S20.8 (journal-only): detect a move-and-edit conflict shape.

    One side MOVED a base block (its content reappears at a different
    position at >= ``verbatim_threshold`` line-sequence similarity — the
    plan's ">70% verbatim match") while the OTHER side EDITED the same
    base block in place. The old ``_try_move_transplant`` took the
    mover's text wholesale — the editor's delta on the moved content
    was dropped — and is RETIRED (RR-N-06; the transplant engine itself
    was rejected, S30-139). This detector MEASURES the shape (which
    side moved, where the block went, what the editor changed) so a
    future enabling decision rests on live distribution data
    (sprint-18 discipline: journal-only first). Pure measurement — no
    behavioral change.

    Returns ``{"candidates": [...]}`` (max 3, best verbatim ratio first)
    or None when no moved-and-edited block pair exists.

    Measurement boundary (documented): a RELOCATION is visible to a line
    diff only as delete + similar-insert elsewhere — when the moved block
    is the diff's longest match, difflib anchors ON it and expresses the
    move as the surrounding blocks relocating (a pure order-inversion is
    ambiguous to any differ). The detector therefore catches the shape
    where the mover's diff carries an explicit relocation — typically a
    move that left new content behind — which is also the splice-breaking
    shape in practice.
    """
    import difflib as _dl

    bl = (base or "").splitlines()
    if len(bl) < min_block_lines:
        return None
    results: list[dict] = []
    for mover_label, mover_text, editor_text in (
            ("current", current, replayed), ("replayed", replayed, current)):
        ml = (mover_text or "").splitlines()
        deletes: list[tuple[int, int]] = []
        inserts: list[tuple[int, int]] = []
        for tag, i1, i2, j1, j2 in _dl.SequenceMatcher(
                None, bl, ml, autojunk=False).get_opcodes():
            if tag == "delete":
                deletes.append((i1, i2))
            elif tag == "insert":
                inserts.append((j1, j2))
            elif tag == "replace":
                deletes.append((i1, i2))
                inserts.append((j1, j2))
        el = (editor_text or "").splitlines()
        for d_i1, d_i2 in deletes:
            if d_i2 - d_i1 < min_block_lines:
                continue
            del_lines = bl[d_i1:d_i2]
            best = None
            for j1, j2 in inserts:
                if j2 - j1 < min_block_lines:
                    continue
                ratio = _dl.SequenceMatcher(
                    None, del_lines, ml[j1:j2], autojunk=False).ratio()
                if ratio >= verbatim_threshold and (
                        best is None or ratio > best[0]):
                    best = (ratio, j1, j2)
            if best is None:
                continue  # deletion without a matching re-insertion
            ratio, j1, j2 = best
            # The EDITOR's delta on the same base span (base coordinates).
            delta_ops = [
                op for op in _dl.SequenceMatcher(
                    None, bl, el, autojunk=False).get_opcodes()
                if op[0] != "equal" and op[2] > op[1]
                and not (op[2] <= d_i1 or op[1] >= d_i2)
            ]
            if not delta_ops:
                continue  # the editor never touched the moved block
            delta_lines = sum(
                (op[2] - op[1]) + (op[4] - op[3]) for op in delta_ops)
            results.append({
                "mover": mover_label,
                "base_span": [d_i1, d_i2],
                "moved_to": [j1, j2],
                "verbatim_ratio": round(ratio, 3),
                "block_lines": d_i2 - d_i1,
                "editor_delta_ops": len(delta_ops),
                "editor_delta_lines": delta_lines,
            })
    if not results:
        return None
    results.sort(key=lambda r: -r["verbatim_ratio"])
    return {"candidates": results[:3]}


# NOTE: _try_move_transplant (Rule 3.6) was REMOVED (RR-N-06). It
# detected "mover prepended >= 6 lines with base's first 10 lines
# verbatim below, editor changed anything" and returned the MOVER'S
# TEXT WHOLESALE — the editor's entire diff silently dropped, by the
# rule's own S20.8 admission. No firing was correct: the cascade gate
# requires both sides changed, and shapes where the editor conceded are
# owned by one_sided_change above. A real transplant engine was
# rejected (S30-139, the flag law). These shapes now fall through to
# disjoint_edits / zealous_merge / the entity-level rules, which carry
# both sides or defer to the LLM. The journal-only shape measurement
# (_detect_move_edit_shape above) remains for a future engine decision.


def _base_deleted_lines(base: list[str], other: list[str]) -> set[int]:
    """Base line indices (0-based) that ``other`` deletes."""
    deleted: set[int] = set()
    matcher = line_matcher(base, other)
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag == "delete":
            deleted.update(range(i1, i2))
    return deleted


def _base_removed_lines(base: list[str], other: list[str]) -> set[int]:
    """Base line indices (0-based) that ``other`` no longer carries.

    Superset of ``_base_deleted_lines``: a deletion can hide inside a
    REPLACE opcode (difflib coalesces "modify line + delete line" into
    one multi-line replace), which the delete-only helper can't see —
    r10's blind spot. Replace spans that net-lose base lines count their
    unmatched tail as removed."""
    removed: set[int] = set()
    matcher = line_matcher(base, other)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "delete":
            removed.update(range(i1, i2))
        elif tag == "replace" and i2 - i1 > j2 - j1:
            removed.update(range(i1 + (j2 - j1), i2))
    return removed


def _side_line_fates(base: list[str], side: list[str]):
    """Alignment-aware per-line fate of one side vs the base.

    Returns ``(replacements, insertions)`` — replacements maps a base line
    index to its 1:1 modified replacement, insertions maps a base anchor
    index to the side's inserted lines before it — or None when any change
    is not a clean 1:1 modify or pure insert (multi-line replaces and
    deletions decline; the caller/LLM handles those).

    Positional indexing (side[i] vs base[i]) is WRONG the moment a side
    deleted or inserted lines: everything after shifts and the walk
    silently drops content — the r40 modify/delete data-loss class.
    """
    repl: dict[int, str] = {}
    ins: dict[int, list[str]] = {}
    matcher = line_matcher(base, side)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "replace":
            if i2 - i1 != j2 - j1:
                return None
            for k in range(i2 - i1):
                repl[i1 + k] = side[j1 + k]
        elif tag == "insert":
            ins.setdefault(i1, []).extend(side[j1:j2])
        elif tag == "delete":
            return None
    return repl, ins


def _has_delete_adjacent_to_other_change(
    base: list[str], current: list[str], replayed: list[str]
) -> bool:
    """True if one side DELETES a base line whose NEIGHBOR the other side changed.

    A deletion adjacent to the other side's edit is a genuine conflict (git
    flags it — the diffs overlap when aligned), but a line-by-line walk would
    apply the deletion as a one-sided change and silently drop the line the
    other side's edit abuts. ``adjacent`` = the deleted line's immediate
    neighbor (line±1) is in the other side's changed set. A deletion far from
    any of the other side's changes is safe to apply (a real one-sided delete).
    """
    cur_deleted = _base_removed_lines(base, current)
    rep_deleted = _base_removed_lines(base, replayed)
    cur_changed = _base_changed_lines(base, current)
    rep_changed = _base_changed_lines(base, replayed)
    n = len(base)

    def _adjacent(deleted: set[int], other_deleted: set[int], other_changed: set[int]) -> bool:
        for idx in deleted:
            # Only a line the OTHER side did NOT also delete is a real
            # modify/delete conflict. When both sides "delete" the same line
            # (e.g. the conflict unit's base is the whole file but current/
            # replayed are just the marker block — lines outside the block
            # appear deleted by both), it's agreed context, not a conflict.
            if idx in other_deleted:
                continue
            if idx - 1 >= 0 and (idx - 1) in other_changed:
                return True
            if idx + 1 < n and (idx + 1) in other_changed:
                return True
        return False

    return _adjacent(cur_deleted, rep_deleted, rep_changed) or _adjacent(rep_deleted, cur_deleted, cur_changed)


# ---------------------------------------------------------------------------
# Token-level disjoint resolution (Summer, layer 3)
# ---------------------------------------------------------------------------

# Maximum total non-blank lines (base + current + replayed) for token_disjoint
# to engage. Originally 12 (scoped to small inline conflicts); raised to 500
# after the C++ corpus analysis showed the overlap computation is correct at
# scale but the guard was blocking it on real-world conflict blocks (100-2000+
# lines). The histogram diff is efficient enough for larger inputs, and the
# splice is correct regardless of size. Cases exceeding 500 lines are the
# entity-splitting targets (handled separately).
TOKEN_DISJOINT_MAX_LINES = 500

# Summer-style 4-category tokenization (letters/digits/whitespace/symbols):
# every character belongs to exactly one category, so the round-trip
# (tokenize → detokenize) is lossless and the merged text reconstructs exactly.
# This is what lets the rule reassemble a line from its edited tokens without
# dropping punctuation or whitespace.
_TOKEN_RE = re.compile(r"[A-Za-z_]+|[0-9]+|\s+|[^\sA-Za-z0-9]+")


def _tokenize(text: str) -> list[str]:
    """Split ``text`` into Summer's 4 token categories (lossless)."""
    return _TOKEN_RE.findall(text or "")


# Token equivalence classes: semantically identical tokens mapped to a canonical
# form for COMPARISON ONLY (overlap detection, disjointness checking). The
# original tokens are always preserved in the splice output. This lets the
# resolver recognize that NULL→nullptr or and→&& are the same change, resolving
# via identical_sides instead of escalating to the LLM.
_TOKEN_EQUIV: dict[str, str] = {
    # Null pointers
    "NULL": "nullptr",
    # Boolean literals (C macros)
    "TRUE": "true", "FALSE": "false",
    # C++ operator keyword alternatives
    "and": "&&", "or": "||", "not": "!",
    "bitand": "&", "bitor": "|", "xor": "^", "compl": "~",
    "and_eq": "&=", "or_eq": "|=", "xor_eq": "^=", "not_eq": "!=",
    # RR29-79: the four std:: entries are DELETED — they were dead
    # from birth (the tokenizer splits '::' into the symbol class, so
    # no single token ever carried a 'std::' prefix; an exact
    # single-token lookup could never see them) and the table stopped
    # advertising an equivalence the mechanism cannot express. The
    # recognition gap is real and REGISTERED: std::move(x) vs move(x)
    # still diffs as a two-token delete, falsely declining
    # identical-intent sides — closing it needs an index-preserving
    # pair normalization threaded through the token-disjoint seat's
    # raw splicing (a surgery on the ops' coordinate contract, not a
    # table edit).
}


def _norm_tok(tok: str) -> str:
    """Return the canonical form of a token for comparison purposes."""
    return _TOKEN_EQUIV.get(tok, tok)


def _norm_tokens(toks: list[str]) -> list[str]:
    """Normalize a token list for comparison (preserves length — the
    op indices consumers splice with index the RAW token list, so a
    normalizer that DROPS tokens would misalign every later op)."""
    return [_norm_tok(t) for t in toks]


# Macro-atomic tokenization: detect ALL-CAPS macro invocations and treat each
# as a single atomic token so token_disjoint can't interleave inside it.
_MACRO_NAME_RE = re.compile(r"^([A-Z_][A-Z_0-9]*)\s*$")


def _tokenize_with_macros(text: str) -> list[str]:
    """Tokenize text, treating ALL-CAPS macro invocations as ATOMIC
    tokens — the token IS the macro's own joined text.

    A macro invocation is an ALL-CAPS identifier immediately followed
    by ``(``, extending to the matching ``)`` with balanced paren
    tracking. This prevents token_disjoint from splicing tokens
    inside macro arguments (a common source of garbled output in
    C++ codebases that use macros, like ClickHouse).

    RR-N-05: the previous design emitted POSITIONAL ``__MACRO_N``
    placeholders with a per-text lookup — with only the base's lookup
    kept at the merge sites, a side's macro-argument edit compared
    EQUAL to base's placeholder and detokenization restored BASE's
    macro text (the edit silently dropped), and a side's ADDED macro
    had no lookup entry so the literal text ``__MACRO_0`` leaked into
    the output. The atomic-token contract fixes both by construction:
    ``FOO(1)`` and ``FOO(2)`` are different tokens, an added macro
    carries its own text, and detokenization is a plain join.
    """
    toks = _tokenize(text)
    out: list[str] = []
    i = 0
    while i < len(toks):
        tok = toks[i]
        # Check if this is an ALL-CAPS identifier followed by '('
        if (
            _MACRO_NAME_RE.match(tok)
            and i + 1 < len(toks)
            and toks[i + 1].lstrip().startswith("(")
        ):
            # Find the matching ')' via paren-depth tracking
            depth = 0
            j = i + 1  # start at '('
            macro_toks: list[str] = []
            found_close = False
            while j < len(toks):
                macro_toks.append(toks[j])
                stripped = toks[j].lstrip()
                # Count parens (they may share tokens with whitespace)
                for ch in stripped:
                    if ch == "(":
                        depth += 1
                    elif ch == ")":
                        depth -= 1
                        if depth == 0:
                            found_close = True
                            break
                if found_close:
                    break
                j += 1
            if found_close and depth == 0:
                # The macro invocation becomes ONE token: its own text
                out.append(tok + "".join(macro_toks))
                i = j + 1
                continue
        out.append(tok)
        i += 1
    return out


def _detokenize(tokens: list[str]) -> str:
    """Rejoin tokens into the original text (inverse of :func:`_tokenize`)."""
    return "".join(tokens)


# NOTE: _try_broaden_base was removed — base broadening for token rules is
# fundamentally unsafe. token_disjoint reconstructs its output by walking bt
# (the base tokens) and applying replacements; if bt is the full enclosing
# function, the output is the full function text, not the conflict hunk —
# corrupting the splice. mechanical_reapply_merge diffs the base against the
# sides; a full-function base vs a hunk-sized side produces massive diffs that
# fail the mechanical-side guard. The enclosing_node_text remains available on
# structural_metadata for other uses (prompt context, entity rules).


def _raw_token_change_ops(
        base_toks: list[str],
        other_toks: list[str]) -> list[tuple[int, int, list[str]]]:
    """RR13-03: the RAW (un-normalized) token diff.

    A diff taken through _norm_tokens maps every _TOKEN_EQUIV pair to
    one canonical form — and every _LINT_TRANSFORM IS a _TOKEN_EQUIV
    pair, so a pure lint pass produced EMPTY ops and Path 1's
    mechanical classification saw an unchanged side (dead: only Path
    2's >=5 frequency threshold ever detected small lint conflicts).
    This one returns (base_start, base_end_excl, replacement_toks) with
    no equivalence folding."""
    ops: list[tuple[int, int, list[str]]] = []
    m = line_matcher(base_toks, other_toks)
    for tag, i1, i2, j1, j2 in m.get_opcodes():
        if tag != "equal":
            ops.append((i1, i2, other_toks[j1:j2]))
    return ops


def _raw_ops_with_folds(
        base_toks: list[str],
        other_toks: list[str]) -> "tuple[list[tuple[int, int, list[str]]], bool]":
    """R31-F1 (RF-695): the ONE op table for the token-disjoint seat.

    A single raw diff per side — ``(base_start, base_end_excl,
    replacement_toks)`` — plus ``has_real_edit``: whether ANY op
    survives _TOKEN_EQUIV folding (its replacement normalizes equal
    to its run ⇒ equivalence-only, the lint class). Classification
    AND splice consume the same table: the old seat classified on
    the normalized diff and spliced the raw one — two coordinate
    systems joined by an unchecked boundary that RR29-67 introduced
    and RR31-01 had to bolt a recheck onto; raw spans subsume the
    normalized ones (raw-equal tokens are norm-equal), so the gates
    run once, on raw, and the folded view survives only as the
    no-real-edit early decline."""
    ops = _raw_token_change_ops(base_toks, other_toks)
    has_real = any(
        _norm_tokens(repl) != _norm_tokens(base_toks[i1:i2])
        for i1, i2, repl in ops)
    return ops, has_real


def _token_offsets(base_toks: list[str]) -> list[int]:
    """Character offset of each base token's start (lossless tokens:
    the prefix sum of their lengths IS the exact mapping)."""
    offs: list[int] = []
    _p = 0
    for t in base_toks:
        offs.append(_p)
        _p += len(t)
    return offs


def _signature_coupled(base: str, base_toks: list[str],
                       raw_cur: list, raw_rep: list) -> "str | None":
    """TRIAL-R102-a (duckdb-0395): do the two sides' edits sit in
    COUPLED parts of one function declaration?

    token_disjoint's contract is token-GEOMETRIC — "the changed
    base-token spans don't intersect". That is not semantic
    composability. A declaration's RETURN TYPE is coupled to WHAT THE
    FUNCTION RETURNS AND TAKES. 0395: one side replaced the return
    type (``string`` -> ``Identifier``), the other replaced the
    parameters and the return (``ParseResult &parse_result`` ->
    ``const string &identifier; return identifier;``). By index the
    edits are disjoint, so the rule spliced them into ``Identifier
    f(..., const string &identifier) { return identifier; }`` — a
    signature in NEITHER parent that returns a string where it
    declares an Identifier. No model saw the conflict.

    Returns a short reason when coupled, None when the shape is free.
    Deliberately NARROW — the guard only needs to be right on average
    and fail safe (a decline hands the shape to the composer):
    - needs a C-style declaration head in ``base`` (``_RE_C_HEAD``
      splits return type / name / parameter list). No head -> None:
      the guard is inert on assignments, calls, macro bodies — and on
      languages whose return type follows the parameters (Rust's
      ``fn f(a: u32) -> u64``), which this does not try to parse.
    - one side's edits must lie WHOLLY in the return-type prefix;
    - the other side must edit a ``return`` STATEMENT in the body (the
      returned value is what the declared type governs). Edits to
      anything else do not couple to the return type and keep merging:
      a local variable, a called function outside the return, AND THE
      PARAMETER LIST — a parameter rename beside a return-type change
      splices into the oracle (php-history-0069; the recorded-trial
      sweep's counterexample to the wider rule).
    - both must be replacements (``i1 != i2``). A PURE INSERTION is the
      fragment-superset shape (serde-0040: a param line inserted +
      return type changed — a pinned ORACLE merge) and never trips
      this."""
    m = _RE_C_HEAD.search(base)
    if not m:
        return None
    offs = _token_offsets(base_toks)
    ret_hi = m.end(1)                 # return-type prefix: [0, ret_hi)
    par_lo, par_hi = m.start(3), m.end(3)
    head_hi = m.end(0)                # the body starts here
    body = base[head_hi:]
    # every `return` statement's character span in the body (the one
    # body construct the return type governs)
    ret_stmts = [mm.span() for mm in _RE_BODY_RETURN.finditer(body)]
    ret_stmts = [(head_hi + a, head_hi + b) for a, b in ret_stmts]

    def _classify(ops) -> set:
        z: set = set()
        saw_insert = False
        for i1, i2, _r in ops:
            if i1 == i2:
                # A pure insertion. Inside the parameter list or a
                # return statement it is every bit as coupled as a
                # replacement (``return a;`` -> ``return a + 1;`` IS an
                # insertion) — classify it by its anchor. ANYWHERE else
                # it is the fragment-superset shape (serde-0040: whole
                # new lines inserted beside a return-type edit — a
                # pinned ORACLE merge): that opts the side OUT entirely.
                a_ = offs[i1] if i1 < len(offs) else len(base)
                _in_par = par_lo <= a_ <= par_hi
                _in_ret = any(x <= a_ <= y for x, y in ret_stmts)
                if _in_par:
                    z.add("par")
                    continue
                if _in_ret:
                    z.add("retval")
                    continue
                saw_insert = True
                continue
            lo = offs[i1]
            hi = offs[i2 - 1] + len(base_toks[i2 - 1])
            if lo < ret_hi:
                z.add("ret")
            if hi > par_lo and lo < par_hi:
                z.add("par")
            for a, b in ret_stmts:
                if hi > a and lo < b:
                    z.add("retval")
                    break
        if saw_insert:
            return set()                 # fragment-superset: not coupled
        return z

    zc, zr = _classify(raw_cur), _classify(raw_rep)
    if not zc or not zr:
        return None
    # THE COUPLING IS THE RETURN STATEMENT, not the parameter list.
    # The sweep over every recorded token_disjoint use found the wider
    # "parameter list counts" rule un-resolving php-history-0069 — a
    # sim-1.0 PASS where a return-type change (int -> zend_result) and a
    # parameter RENAME (len -> extra_len) spliced into exactly the
    # oracle. A parameter-list edit alone is independent of the return
    # type. What couples is the other side REWRITING WHAT THE FUNCTION
    # RETURNS (0395: ``return list_pr.Child<...>(0).identifier;`` ->
    # ``return identifier;`` alongside the parameter rewrite) — the
    # merged return value then no longer matches the merged return type.
    for a, b in ((zc, zr), (zr, zc)):
        if a == {"ret"} and "retval" in b:
            return ("return type edited on one side; a return statement "
                    "edited on the other — the returned value no longer "
                    "matches the declared type")
    return None


def _try_token_disjoint(base: str, current: str, replayed: str,
                        declines: "list | None" = None) -> str | None:
    """Merge two sides whose edits touch DISJOINT TOKENS on the same text.

    Survey §4.2 (Summer, layer 3): the line-granular rules decline when two
    sides change the same line, even if they changed different tokens on it
    (a value bump + a rename on one assignment; two signature edits at different
    positions). Token granularity recognizes these as disjoint: align each side
    against base at the token level, and if the changed base-token spans don't
    intersect, splice both edits in. This is the safe, disjoint subset of
    Summer's token-rewrite idea — no move rules, no heuristics, just disjoint-
    token splicing with the same safety contract as :func:`_try_disjoint_merge`
    (one granularity finer).

    Returns None (decline → LLM) when: the conflict is too large (exceeds
    :data:`TOKEN_DISJOINT_MAX_LINES`), either side has no token changes, or the
    changed token spans overlap (a genuine token-level conflict). Scoped to small
    conflicts so the reconstruction stays local and auditable.
    """
    # Budget guard: only fire on small conflicts. Token reconstruction is
    # provably local, but keeping it cheap and obviously-correct matters.
    total_lines = sum(
        1 for t in (base, current, replayed) for ln in t.splitlines() if ln.strip()
    )
    if total_lines > TOKEN_DISJOINT_MAX_LINES:
        return None

    # Modify/delete guard: an EMPTY side is a deletion. Treating the empty
    # side as "no token additions" makes every add look disjoint and the
    # splice silently keeps the modified file — dropping the other side's
    # deletion intent (the AU/UA whole-file class that block-capture and
    # _accept_deletion own). Decline so the modify/delete flow decides.
    if not current.strip() or not replayed.strip():
        return None

    # Macro-atomic tokenization: ALL-CAPS macro invocations are single
    # atomic tokens (their own text — RR-N-05) so the diff can't
    # interleave inside them.
    bt = _tokenize_with_macros(base)
    ct = _tokenize_with_macros(current)
    rt = _tokenize_with_macros(replayed)
    # R31-F1 (RF-695): ONE table per side — the raw ops plus the
    # has-real-edit fold flag. The old seat classified on the
    # normalized diff and spliced the raw one (RR29-67), a boundary
    # RR31-01 had to re-check; the raw table subsumes the normalized
    # one, so the gates run once, here, on the ops the splice
    # actually consumes.
    raw_cur, cur_real = _raw_ops_with_folds(bt, ct)
    raw_rep, rep_real = _raw_ops_with_folds(bt, rt)
    if not cur_real or not rep_real:
        return None  # a side whose every change folds to equivalence —
        # lint-only sides carry no merge intent; an earlier rule owns them
    # TRIAL-R43 IC8 (the agreed-addition law, token-level): a PURE
    # INSERTION one side carries whose token text EQUALS the other
    # side's insertion is ONE intent — both sides added the same text
    # (duckdb-0052's ActiveGrammarExtensionsSetting header, the sides'
    # copies differing only in indentation). Emitting both duplicated
    # the header in a validator-accepted buffer (the extra `{` fed the
    # brace repair, IC7); the entity walk dedups by identity — the
    # token walk spliced both. Drop the replayed copy (current's rides).
    _cur_ins = {tuple(r): i1 for i1, i2, r in raw_cur if i1 == i2}
    if any(i1 == i2 and tuple(r) in _cur_ins for i1, i2, r in raw_rep):
        raw_rep = [op for op in raw_rep
                   if not (op[0] == op[1] and tuple(op[2]) in _cur_ins)]

    # Test for overlap on base-token indices. Two cases must count as conflict:
    #  (a) replace/delete spans that intersect (both sides change the same token);
    #  (b) pure insertions (i1 == i2) anchored at the same base position — their
    #      relative order is ambiguous (like zealous_merge/disjoint_edits, which
    #      deliberately refuse pure insertions for exactly this reason).
    # RR31-01's law, now the ONLY gate pass: a raw collision — including
    # one the old normalized gates folded invisible (a lint rewrite vs
    # a deletion of the same token: the override/garbage splice shapes)
    # — declines with the collision JOURNALED for the census.
    cur_spans: set[int] = set()
    cur_insert_anchors: set[int] = set()
    for i1, i2, _ in raw_cur:
        if i1 == i2:
            cur_insert_anchors.add(i1)
        else:
            cur_spans.update(range(i1, i2))
    rep_spans: set[int] = set()
    rep_insert_anchors: set[int] = set()
    for i1, i2, _ in raw_rep:
        if i1 == i2:
            rep_insert_anchors.add(i1)
        else:
            rep_spans.update(range(i1, i2))
    _collide = None
    if cur_spans & rep_spans:
        _collide = sorted(cur_spans & rep_spans)[0]
    elif cur_spans & rep_insert_anchors:
        _collide = sorted(cur_spans & rep_insert_anchors)[0]
    elif rep_spans & cur_insert_anchors:
        _collide = sorted(rep_spans & cur_insert_anchors)[0]
    elif cur_insert_anchors & rep_insert_anchors:
        _collide = sorted(cur_insert_anchors & rep_insert_anchors)[0]
    if _collide is not None:
        if declines is not None:
            declines.append((
                "raw_splice_collision",
                {"anchor": _collide, "rule": "token_disjoint"}))
        return None  # raw collision -> the LLM owns it

    # TRIAL-R102-a (duckdb-0395): token-disjoint is not semantic
    # composability — a declaration's return type and its parameter
    # list/body are COUPLED. One side editing each is disjoint by index
    # and incoherent by meaning; decline (journaled, the census channel)
    # so the shape reaches the composer, never a certified chimera.
    _coupled = _signature_coupled(base, bt, raw_cur, raw_rep)
    if _coupled is not None:
        if declines is not None:
            declines.append((
                "token_disjoint_signature_coupled",
                {"rule": "token_disjoint", "reason": _coupled}))
        return None

    # Disjoint: walk base tokens, applying both sides' replacements at their
    # spans. An edit at base index i replaces tokens [i, end) with `repl`. A
    # PURE INSERTION (i1 == i2) is anchored BEFORE base token i: emit the
    # insertion, then ALSO emit base[i] and advance (i += 1) — otherwise the
    # walk sets i=end=i and loops forever. (Two disjoint pure insertions at
    # different anchors are unambiguous: each lands before its own anchor.)
    merged_ops: dict[int, list[tuple[int, list[str]]]] = {}
    for i1, i2, repl in raw_cur + raw_rep:
        merged_ops.setdefault(i1, []).append((i2, repl))
    # order per anchor: pure insertions (end == i) BEFORE span
    # replacements — the insertion lands before the anchor's own
    # replacement tokens
    for _k in merged_ops:
        merged_ops[_k].sort(key=lambda t: 0 if t[0] == _k else 1)
    out: list[str] = []
    i = 0
    n = len(bt)
    while i < n:
        if i in merged_ops:
            for _end, repl in merged_ops[i]:
                out.extend(repl)
            # the widest consuming op defines the jump; insertions
            # alone keep base[i] (landing before it)
            jump = max(_end for _end, _ in merged_ops[i])
            if jump > i:
                # A replace/delete: jump past the consumed base span.
                i = jump
            else:
                # A pure insertion: keep base[i] and advance (the insertion
                # lands before it). Guards against the i=end=i infinite loop.
                out.append(bt[i])
                i += 1
        else:
            out.append(bt[i])
            i += 1
    # Trailing pure insertions anchored AT n (after the last base token) are
    # recorded at index n, which the loop above (i < n) never reaches. Emit them.
    if n in merged_ops:
        for _end, repl in merged_ops[n]:
            out.extend(repl)
    result_text = _detokenize(out)
    # Line-expansion guard: token_disjoint edits tokens WITHIN existing lines.
    # When one side expanded the base into many more lines (a rewrite, not a
    # token-level edit), the token splice pulls tokens from different lines of
    # the expanding side into a new multi-line structure — producing garbled
    # hybrid lines that are individually plausible but collectively wrong. This
    # is NOT the disjoint-token scenario the rule was designed for. Decline when
    # one side's line count is more than 2x the base's (a rewrite) while the
    # other side is close to the base (a token edit). (Catches the clickhouse-
    # 0024 defect where a 1-line base was expanded by current into 4 lines, and
    # the token splice mixed those 4 lines with replayed's token edit.)
    _base_nb = sum(1 for l in base.split("\n") if l.strip())
    _cur_nb = sum(1 for l in current.split("\n") if l.strip())
    _rep_nb = sum(1 for l in replayed.split("\n") if l.strip())
    if _base_nb > 0:
        _cur_expansion = _cur_nb / _base_nb
        _rep_expansion = _rep_nb / _base_nb
        # If one side expanded >>2x while the other is ~1x, it's a rewrite vs
        # token-edit — not a safe disjoint-token merge.
        if (
            (_cur_expansion > 2.0 and _rep_expansion <= 1.5)
            or (_rep_expansion > 2.0 and _cur_expansion <= 1.5)
        ):
            # one side rewrote — not safe for token_disjoint; the decline
            # reaches the census channel like the two guards above it
            if declines is not None:
                declines.append((
                    "token_disjoint_line_expansion",
                    {"rule": "token_disjoint",
                     "rewriter": ("current" if _cur_expansion > 2.0
                                  else "replayed"),
                     "base_lines": _base_nb, "current_lines": _cur_nb,
                     "replayed_lines": _rep_nb}))
            return None
    return result_text


# ---------------------------------------------------------------------------
# Mechanical re-application: rewrite-vs-rename interleave
# ---------------------------------------------------------------------------

#: Max token-change-ops for a side to be classified as "mechanical".
_MECHANICAL_MAX_OPS = 20
#: Each mechanical op replaces at most this many base tokens / replacement tokens.
_MECHANICAL_MAX_OP_SIZE = 4
#: Max base lines a mechanical side may change (beyond this = semantic rewrite).
_MECHANICAL_MAX_LINES = 3


def _base_changed_line_count(base: str, side: str) -> int:
    """Number of base lines that differ from ``side`` (non-equal opcodes)."""
    matcher = line_matcher(base.split("\n"), side.split("\n"))
    changed = 0
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag != "equal":
            changed += max(i2 - i1, 1)
    return changed


def _is_mechanical_side(
    ops: list[tuple[int, int, list[str]]],
    base_tok_count: int,
    base: str,
    side: str,
) -> bool:
    """True when a side's changes are purely small, sparse substitutions.

    A mechanical side makes only small, local swaps (API rename,
    operator-keyword lint). Three conditions:
    1. Each token op is small: ≤ ``_MECHANICAL_MAX_OP_SIZE`` base/replacement tokens.
    2. The total changed base tokens are a SMALL FRACTION of the base (≤25%).
    3. The side changes FEW base lines (≤ ``_MECHANICAL_MAX_LINES``). A semantic
       rewrite changes many lines even when each token-level op is small
       (renaming identifiers across a function). This line-level check is what
       distinguishes "rename one keyword" (mechanical) from "rewrite a function
       body with new identifiers" (semantic).
    """
    if not ops or len(ops) > _MECHANICAL_MAX_OPS:
        return False
    changed_base_toks = 0
    for i1, i2, repl in ops:
        span = i2 - i1
        if span > _MECHANICAL_MAX_OP_SIZE:
            return False
        if len(repl) > _MECHANICAL_MAX_OP_SIZE:
            return False
        changed_base_toks += span
    # Sparse: the mechanical edits touch at most 25% of base tokens.
    if base_tok_count > 0 and changed_base_toks > base_tok_count * 0.25:
        return False
    # Few changed lines: a mechanical edit touches a handful of base lines,
    # not a multi-line rewrite.
    changed_lines = _base_changed_line_count(base, side)
    if changed_lines > _MECHANICAL_MAX_LINES:
        return False
    return True


def _token_seq_carried(needle: list, hay: list) -> bool:
    """Does the inserted token SEQUENCE appear contiguously in the
    semantic side's tokens (whitespace-insensitive)?

    RR52-03: the old carried test was bag-of-words membership
    (``_t not in sem_toks`` — a token ANYWHERE made the insertion
    "carried"), so an inserted ``x++;`` escaped the decline whenever
    ``x`` occurred anywhere in the rewrite — the statement still
    vanished, journal-only. "Carried" means the rewrite re-expresses
    the inserted content: the whole token run, in order, adjacent
    (pure-whitespace tokens stripped on both sides — a re-spaced
    duplicate still counts).
    """
    n = [t for t in needle if t.strip()]
    h = [t for t in hay if t.strip()]
    ln, lh = len(n), len(h)
    if ln == 0 or ln > lh:
        return False
    return any(h[i:i + ln] == n for i in range(lh - ln + 1))


def _comment_line_prefixes(lang: str | None) -> tuple:
    """RR53-02: the COMMENT-ONLY whitelist's per-class marker map.

    The RR52-06 whitelist was language-AGNOSTIC —
    ``("//", "/*", "*", "#")`` for every language — and ran as the
    classifier's FIRST leg: ``*p;`` (a cpp deref statement) and
    ``#define M(x) x;`` (a macro definition) are CODE-INITIAL in the
    brace family, and the whitelist silently re-landed the RR52-01
    drop disease for them (probed end-to-end: an accepted
    mechanical_reapply_merge without the ``*p;``). The map is
    per-class now: ``#``-comment members get ``#`` alone (a ``#``
    line is CODE in the brace family), ``--`` members get ``--``
    (the old map never whitelisted them — RR52-06's observable
    survived there: a ``-- note`` insertion declined the whole
    rule), and the brace/terminator default gets ``//``/``/*``/``*/``
    plus the star-SPACE continuation — a bare ``*`` or ``#`` is
    never a comment there.
    """
    l = (lang or "").strip().lower()
    if l in ("python", "py", "yaml", "yml", "makefile", "coffee"):
        return ("#",)
    if l in ("elm", "haskell", "hs"):
        return ("--",)
    if l == "haml":
        return ("-#", "/")
    if l == "slim":
        return ("/",)
    if l in ("jade", "stylus"):
        return ("//",)
    return ("//", "/*", "*/", "* ")


# RR55-01/RF-955: the binding-class extractor behind the identifier
# leg. The RR53-08 extractor saw ONLY `=`-assignment targets — the
# coordinator's use-site-only rename (`use(y);` with `int run(int x)`
# staying) shipped `y` bound NOWHERE in an accepted merge because no
# `=`-target ever named the parameter. The class list (RF-955: one
# pin fixture per class, the law-removed probe run per class):
#
#   1. assignment targets — C type/pointer prefixes (``unsigned
#      long x =``, ``char *msg =``), tuple-unpack LHS (``a, b =``),
#      attribute targets (``self.w =`` — the dotted chain binds its
#      LAST name), and C multi-declarator tails (``int x = 1, y = 2;``)
#   2. def/fn-head names and parameters — python ``def f(a, b=1)`` /
#      C-family ``ret name(type a, char *b) {`` heads and ``catch``
#      clauses (the shape regexes run language-agnostically; a head
#      needs a NAME before the parens, so calls never match)
#   3. for-targets — python ``for x, y in``, C init assignments
#      (``for (int i = 0;``) and range-fors (``for (auto& p : xs)``)
#   4. ``with``/``except``-``as`` clauses (python)
#   5. imports — ``import m`` (the first component), ``from m import
#      x, y as z`` (each bound name/alias)
#   6. kwarg/default names — the ``(name=`` / ``, name=`` shapes
#      (call kwargs and def defaults; a kwarg is a loose "binding" —
#      the leg's algebra needs NAME-SLOT visibility, not scope truth:
#      a kwarg rename or a ``self.w`` rename must show in the
#      base/side/merged binding sets symmetrically or the half-rename
#      composes unseen)
#
# The honest boundaries: C constructor heads (no return type) and
# subscript targets (``x[i] =`` requires x already bound) are not
# extracted; single-identifier C param segments are treated as
# unnamed types. All extraction runs on STRING/COMMENT-BLANKED text
# (RR55-05: the old raw-text bindings let a ``w = demo`` docstring
# line mint a phantom base binding and false-decline a legit merge).
_RE_ASSIGN_LHS = re.compile(
    r"(?m)^[ \t]*(?:[A-Za-z_]\w*[ \t*]+)*"  # C type/pointer prefix(es)
    r"((?:[A-Za-z_]\w*[ \t]*\.[ \t]*)*[A-Za-z_]\w*"  # dotted chains
    r"(?:[ \t]*,[ \t]*"
    r"(?:[A-Za-z_]\w*[ \t]*\.[ \t]*)*[A-Za-z_]\w*)*)"  # tuple LHS
    r"[ \t]*=[^=]")
_RE_DECL_MORE = re.compile(
    r",[ \t]*(?:[A-Za-z_]\w*[ \t*]+)*([A-Za-z_]\w*)[ \t]*=[^=]")
_RE_PY_DEF = re.compile(
    r"(?m)^[ \t]*(?:async[ \t]+)?def[ \t]+([A-Za-z_]\w*)[ \t]*\(([^)]*)\)")
_RE_C_HEAD = re.compile(
    # the return type must be NON-KEYWORD words — a ``return use(x);``
    # line would otherwise mint phantom fn/param bindings
    r"(?m)^[ \t]*((?:(?!return\b|if\b|while\b|switch\b|else\b|case\b|do\b"
    r"|for\b|throw\b|assert\b|sizeof\b)[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*"
    r"[ \t*]+)+)"
    r"([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)[ \t]*\(([^)]*)\)[ \t;{]*")
#: TRIAL-R102-a: a ``return`` statement's span in a declaration body —
#: the one body construct a return type governs (the guard's coupling
#: test for edits below the head).
_RE_BODY_RETURN = re.compile(r"\breturn\b[^;]*;")
_RE_CATCH = re.compile(r"(?m)^[ \t]*\}?[ \t]*catch[ \t]*\(([^)]*)\)")
_RE_PY_FOR = re.compile(
    r"(?m)^[ \t]*for[ \t]+"
    r"([A-Za-z_]\w*(?:[ \t]*,[ \t]*[A-Za-z_]\w*)*)[ \t]+in[ \t]")
_RE_C_FOR_INIT = re.compile(
    r"\bfor[ \t]*\([ \t]*(?:[A-Za-z_]\w*[ \t*]+)*([A-Za-z_]\w*)[ \t]*=[^=]")
_RE_C_FOR_RANGE = re.compile(
    r"\bfor[ \t]*\([ \t]*(?:[A-Za-z_]\w*[ \t*&]+)*([A-Za-z_]\w*)[ \t]*:")
_RE_WITH_AS = re.compile(
    r"(?m)^[ \t]*with\b[^\n]*\bas[ \t]+([A-Za-z_]\w*)")
_RE_EXCEPT_AS = re.compile(
    r"(?m)^[ \t]*except\b[^\n]*\bas[ \t]+([A-Za-z_]\w*)")
_RE_IMPORT_PLAIN = re.compile(r"(?m)^[ \t]*import[ \t]+([A-Za-z_]\w*)")
_RE_IMPORT_FROM = re.compile(
    r"(?m)^[ \t]*from[ \t][\w.]+[ \t]+import[ \t]+([^\n]+)")
_RE_KWARG = re.compile(r"(?:\(|,)[ \t]*([A-Za-z_]\w*)[ \t]*=(?!=)")

# The free-name escapes for the leg's set algebra: keywords can never
# be orphaned references, and a BUILTIN whose merged occurrences are
# all call heads (``id(obj)`` beside an ``id``→``uid`` rename —
# RR55-05 B6) is an external function reference, not a free variable.
_LEG_KEYWORD_ESCAPE = frozenset({
    "False", "None", "True", "and", "as", "assert", "async", "await",
    "break", "case", "class", "continue", "def", "del", "elif", "else",
    "except", "finally", "for", "from", "global", "if", "import", "in",
    "is", "lambda", "match", "nonlocal", "not", "or", "pass", "raise",
    "return", "try", "while", "with", "yield",
    "auto", "bool", "break", "case", "catch", "char", "const",
    "constexpr", "continue", "default", "delete", "do", "double",
    "enum", "extern", "false", "final", "float", "friend", "goto",
    "inline", "int", "long", "mutable", "namespace", "new", "nullptr",
    "NULL", "operator", "override", "private", "protected", "public",
    "register", "short", "signed", "sizeof", "static", "struct",
    "switch", "template", "this", "throw", "throws", "true", "try",
    "typedef", "typename", "union", "unsigned", "using", "virtual",
    "void", "volatile", "TRUE", "FALSE", "boolean", "string", "number",
    "any", "never", "unknown", "let", "var", "fn", "func", "function",
    "impl", "pub", "mut", "crate", "self", "Self", "super",
})
_LEG_BUILTIN_ESCAPE = frozenset({
    "abs", "all", "any", "ascii", "bin", "bool", "bytes", "callable",
    "chr", "classmethod", "complex", "dict", "dir", "divmod", "enumerate",
    "eval", "filter", "float", "format", "frozenset", "getattr",
    "hasattr", "hash", "hex", "id", "input", "int", "isinstance",
    "issubclass", "iter", "len", "list", "map", "max", "min", "next",
    "object", "oct", "open", "ord", "pow", "print", "range", "repr",
    "reversed", "round", "set", "setattr", "slice", "sorted",
    "staticmethod", "str", "sum", "super", "tuple", "type", "vars",
    "zip", "malloc", "calloc", "realloc", "free", "exit", "abort",
    "printf", "fprintf", "sprintf", "snprintf", "memcpy", "memmove",
    "memset", "strcpy", "strncpy", "strlen", "strcmp", "strncmp",
    "assert", "fopen", "fclose", "fread", "fwrite",
})


def _binding_names(blanked: str) -> set:
    """Every binding name the text establishes, per the class list in
    the RR55-01/RF-955 block above. Input MUST already be string- and
    comment-blanked (blank-first — RR55-05's phantom-binding law)."""
    names: set = set()
    for m in _RE_ASSIGN_LHS.finditer(blanked):
        for seg in m.group(1).split(","):
            ids = re.findall(r"[A-Za-z_]\w*", seg)
            if ids:
                names.add(ids[-1])  # dotted chains bind the LAST name
        line_end = blanked.find("\n", m.end())
        tail = blanked[m.end():line_end if line_end != -1 else len(blanked)]
        names.update(_RE_DECL_MORE.findall(tail))
    for m in _RE_PY_DEF.finditer(blanked):
        names.add(m.group(1))
        for seg in m.group(2).split(","):
            ids = re.findall(r"[A-Za-z_]\w*", seg)
            if ids:
                names.add(ids[0])  # python: the first id (skips */**)
    for m in _RE_C_HEAD.finditer(blanked):
        names.add(m.group(2))
        for seg in m.group(3).split(","):
            ids = re.findall(r"[A-Za-z_]\w*", seg)
            # C-family: type + name — bind the LAST id; single-id
            # segments are unnamed types (``void``), never names
            if len(ids) >= 2:
                names.add(ids[-1])
    for m in _RE_CATCH.finditer(blanked):
        ids = re.findall(r"[A-Za-z_]\w*", m.group(1))
        if len(ids) >= 2:
            names.add(ids[-1])
    for m in _RE_PY_FOR.finditer(blanked):
        names.update(x for x in re.findall(r"[A-Za-z_]\w*", m.group(1)))
    names.update(_RE_C_FOR_INIT.findall(blanked))
    names.update(_RE_C_FOR_RANGE.findall(blanked))
    names.update(_RE_WITH_AS.findall(blanked))
    names.update(_RE_EXCEPT_AS.findall(blanked))
    names.update(_RE_IMPORT_PLAIN.findall(blanked))
    # RR57-05: the LOOSE classes, the _RE_KWARG precedent — walrus,
    # annotated assigns, lambda params, comprehension targets, and the
    # augmented-assign family. None of these reach _RE_ASSIGN_LHS (the
    # := / ':' / '+=' shapes don't match its '='-anchored grammar), so
    # a rename touching only them shipped orphaned references in a
    # CERTIFIED merge (the RR55-01 disease for the unnamed classes —
    # law A never found the name in base_bindings, law B's swap arm
    # had no donor).
    names.update(re.findall(r"\(([A-Za-z_]\w*)[ \t]*:=", blanked))
    names.update(re.findall(
        r"^[ \t]*([A-Za-z_]\w*)[ \t]*:(?!=)", blanked, re.M))
    for m in re.finditer(r"lambda[ \t]+([A-Za-z_]\w*(?:[ \t]*,[ \t]*"
                         r"[A-Za-z_]\w*)*)", blanked):
        names.update(x for x in re.findall(r"[A-Za-z_]\w*", m.group(1))
                     if x != "lambda")
    names.update(re.findall(
        r"for[ \t]+([A-Za-z_]\w*)[ \t]+in", blanked))
    for m in re.finditer(
            r"^([ \t]*[A-Za-z_]\w*(?:[ \t]*,[ \t]*[A-Za-z_]\w*)*)"
            r"[ \t]*[-+*/%|&^]?=[ \t]*[^=]", blanked, re.M):
        for seg in re.findall(r"[A-Za-z_]\w*", m.group(1)):
            names.add(seg)
    for m in _RE_IMPORT_FROM.finditer(blanked):
        for seg in m.group(1).split(","):
            tail = seg.split(" as ", 1)
            ids = re.findall(r"[A-Za-z_]\w*", tail[1] if len(tail) > 1 else seg)
            if ids:
                names.add(ids[0])
    names.update(_RE_KWARG.findall(blanked))
    return names


_ATTR_ACCESS = re.compile(r"(?:->|::|\.)[ \t]*[A-Za-z_]\w*")


def _identifier_inconsistent(
    base: str, current: str, replayed: str, merged: str,
    lang: "str | None" = None,
) -> bool:
    """RR53-08 + RR55-01/05 (RF-955): does the composed text orphan an
    identifier — a name one side RENAMED AWAY (law A) or a name a side
    INTRODUCED that the composition references while binding it
    nowhere (law B)?

    The fate walks pick per-line verbatim; when the sides' identifier
    deltas land on differently-attributed lines, the composition can
    carry both names for one entity with at least one unbound (probed:
    ``return send(w)`` beside ``weight = clip(v)`` — ``w`` bound
    nowhere, py_compile green, zero model involvement, a fully
    certified merge). Two laws:

    A (RR53-08, widened to every binding class): for each side that
    ELIMINATED base BINDINGS while INTRODUCING new names
    (rename-shaped — pure deletions belong to the delete validators),
    any eliminated name still referenced in the merged text and not
    RE-BOUND there is an orphaned reference. The elimination is at
    the binding level (a side may rename the binding while still
    USING the old name at lines it left), and the binding extractor
    enumerates every class — the =-only extractor shipped the
    use-site-only rename (``use(y);`` beside ``int run(int x)``,
    RR55-01's coordinator probe).

    B (RR55-01): a side-introduced name referenced in the merged text
    and bound nowhere there, when the side's own text shows either the
    binding (the merge dropped it) or a use-count swap with a base
    binding (``dec(x) == inc(n)`` — the side renamed a base binding's
    uses; the declaration surviving beside the renamed use is the
    half-rename). The swap-evidence gate is what separates a true
    orphan from an external global/function: a call-head-only
    occurrence (``send(w)`` — RR53-08's own fixture treats it as
    externally defined) and the builtin escapes keep legitimate
    merges composing.

    Strings and comments are blanked before the algebra; attribute
    and scoped accesses (``.y``, ``->y``, ``::y``) are not free-name
    references but receiver-qualified pairs (``self.w``) still witness
    an attribute rename's residue; numeric literals are not
    identifiers (RR55-05: a constant bump must not fake
    rename-shapedness).
    """
    from collections import Counter
    from capybase.adapters.structural import (
        _blank_text_strings, _blank_comments)

    def _blank(t: str) -> str:
        return _blank_comments(_blank_text_strings(t or ""), lang)

    def _ids(b: str) -> set:
        return set(re.findall(r"[A-Za-z_]\w*", _ATTR_ACCESS.sub(" ", b)))

    def _counts(b: str) -> Counter:
        return Counter(re.findall(r"[A-Za-z_]\w*", _ATTR_ACCESS.sub(" ", b)))

    def _attr_pairs(b: str) -> set:
        return {(m.group(1), m.group(2)) for m in re.finditer(
            r"([A-Za-z_]\w*)[ \t]*(?=(?:->|::|\.)[ \t]*([A-Za-z_]\w*))", b)}

    base_b = _blank(base)
    merged_b = _blank(merged)
    base_ids = _ids(base_b)
    if not base_ids or not _ids(merged_b):
        return False
    base_counts = _counts(base_b)
    base_bindings = _binding_names(base_b)
    merged_bindings = _binding_names(merged_b)
    merged_free = _ATTR_ACCESS.sub(" ", merged_b)
    merged_pairs = _attr_pairs(merged_b)

    def _orphaned_ref(n: str, own_pairs: set) -> bool:
        """Is n still REFERENCED in the merged text in a position that
        an orphaned name occupies — a FREE occurrence that is not a
        call head (``use(n)`` — the argument/variable positions), or a
        receiver-qualified attribute access (``recv.n`` / ``recv->n``)
        that the text's own side also had (the rename's residue on the
        SAME receiver — ``config.w`` is another object's field, never
        ``self.w``'s orphan)? Call-head-only occurrences (``id(obj)``,
        ``send(w)``) are external function references, not orphans —
        RR55-05 B6's escape, generalized: builtin or not.
        RR57-25: the call-head escape applies ONLY to names the base
        never bound — when base_bindings proves the name was locally
        bound (a def/class/assignment the merge renamed away), a
        remaining call head is a renamed-away local's stale call: an
        orphan, not an external reference. BUILTINS keep the escape
        (RR55-05 B6): once the merge renames the shadowing local
        away (``id = get()`` -> ``uid = get()``), ``id(obj)`` resolves
        to the builtin again — the legitimate call beside a rename."""
        _call_escape = (n not in base_bindings
                        or n in _LEG_BUILTIN_ESCAPE)
        for m in re.finditer(rf"\b{re.escape(n)}\b", merged_free):
            # RR57-06: UNBOUNDED whitespace — the old 4-char window
            # misread a call head with >= 4 spaces before the paren
            # (``id     (obj)``) as a free occurrence and declined a
            # legal composition.
            _is_call = re.match(r"[ \t]*\(", merged_free[m.end():]) is not None
            if not _is_call or not _call_escape:
                return True
        return any(p[1] == n and p in own_pairs for p in merged_pairs)

    for side in (current, replayed):
        side_b = _blank(side)
        side_ids = _ids(side_b)
        side_counts = _counts(side_b)
        side_bindings = _binding_names(side_b)
        gone = base_bindings - side_bindings
        # a pure ATTRIBUTE rename introduces nothing in free ids (the
        # new name lives only as ``recv.weight``) — the attr names
        # carry the introduction
        side_attr_names = {p[1] for p in _attr_pairs(side_b)}
        base_attr_names = {p[1] for p in _attr_pairs(base_b)}
        introduced = {
            n for n in ((side_ids - base_ids)
                        | (side_attr_names - base_attr_names))
            if n not in _LEG_KEYWORD_ESCAPE and n not in _LEG_BUILTIN_ESCAPE}
        if gone and introduced:
            # Law A: the renamed-away binding still referenced, never
            # re-bound.
            for n in gone:
                if n not in merged_bindings and _orphaned_ref(
                        n, _attr_pairs(base_b)):
                    return True
        # Law B: the introduced-name orphan.
        for n in introduced:
            if n in merged_bindings or not _orphaned_ref(
                    n, _attr_pairs(side_b)):
                continue
            if n in side_bindings:
                return True  # the merge dropped the side's own binding
            if side_counts[n] > 0 and any(
                    base_counts[b] - side_counts.get(b, 0) == side_counts[n]
                    for b in (base_bindings & merged_bindings)):
                # RR57-11 fallout, fixed: the count leg requires n to
                # HAVE free uses — an attr-introduced name counts ZERO
                # on the attr-blanked counter, and `0 == 0` fired on
                # every unchanged base binding. Restricting b to
                # `base_bindings & merged_bindings` enforces the law's
                # own premise ("the declaration surviving beside the
                # renamed use is the half-rename"): when a side replaces
                # a removed binding with a new binding + constant RHS
                # (php-history-0003: `attribs = 1; elements = 0;` ->
                # `access_mode = SXE_ACCESS_ATTRIBS;`), the removed
                # binding does not survive in `merged_bindings` and the
                # constant is not a half-renamed use of it.
                return True  # a surviving base binding's uses renamed onto n
    return False


def _insertion_declines_mechanical_reapply(
    raw: str, repl_tokens: list, sem_toks: list, lang: str | None,
) -> bool:
    """RR52-01/03/06 + RR53-02: does a skipped pure-insertion's
    content DECLINE the whole mechanical_reapply rule?

    The law (RR51-18's, completed across the language classes):
    a skipped insertion that carries statement content the semantic
    side LACKS must decline — never a silent drop. Three legs:

    1. COMMENT-ONLY insertions never decline (RR52-06, per-class
       markers per RR53-02): classified on the RAW inserted text by
       LINE against the language's OWN comment prefixes — the
       tokenizer's disjoint symbol/word runs made the old token-level
       marker clause provably dead, and the first language-agnostic
       map whitelisted code-initial lines (``*p;``, ``#define``).
    2. CARRIED insertions never decline (RR52-03): the token
       SEQUENCE appears contiguously in the semantic side — the
       rewrite re-expresses the content, the skip loses nothing.
    3. STATEMENT-GRADE novelty declines — per language class
       (RR52-01, RF-949): the old gate required ``;`` in a token,
       structurally inert for every ``_INDENTATION_SEMANTIC``
       language (none uses ``;``) — the silent statement drop
       persisted there in ACCEPTED merges (probed end-to-end in
       Python). For terminator languages the ``;`` stays the
       statement-grade signal (and keeps the clickhouse-0024
       wrap doctrine — a terminator-free wrap never declines);
       for terminator-free languages a NOVEL word-bearing sequence
       is the signal — content the rewrite lacks is statement
       content in a line-delimited language.
    """
    lines = [ln.strip() for ln in raw.split("\n") if ln.strip()]
    if lines and all(
            ln.startswith(_comment_line_prefixes(lang))
            # RR55-06: the javadoc separator — a stripped BARE ``*``
            # line (exact match; it can never join the prefix tuple,
            # where a bare ``*`` would re-whitelist ``*p;`` — RR53-02's
            # pin) — without it a multi-line comment insertion
            # carrying any ``;`` conservatively declined the rule
            or ln == "*"
            for ln in lines):
        return False  # comment-only — the rewrite's drop stands
    if _token_seq_carried(repl_tokens, sem_toks):
        return False  # carried — the rewrite re-expresses it
    words = [t for t in repl_tokens if t.strip() and re.search(r"\w", t)]
    if not words:
        return False  # pure punctuation (the wrap class) — no content
    if (lang or "").strip().lower() in _INDENTATION_SEMANTIC:
        return True   # terminator-free: novel content IS the signal
    return any(";" in t for t in repl_tokens)


def _try_mechanical_reapply_merge(
    base: str, current: str, replayed: str,
    declines: "list | None" = None,
    lang: str | None = None,
) -> str | None:
    """Merge a wholesale rewrite with a set of small mechanical substitutions.

    ``token_disjoint`` declines when the two sides' changed base-token spans
    overlap. But when one side is a large rewrite (semantic change) and the
    other made only small mechanical substitutions (API rename, lint), the
    correct merge is: take the rewriter's text, then re-apply the mechanical
    substitutions where their base-token anchors survived the rewrite.

    Detection: classify each side via ``_is_mechanical_side``. Require exactly
    one mechanical + one semantic side; decline when both are mechanical
    (token_disjoint should've handled) or both semantic (genuine conflict).

    Merge: walk the mechanical side's ops against base. For each, check whether
    the semantic side's replacement for that base region still contains the
    original base tokens (the anchor survives). If yes, apply the substitution
    onto the semantic text; if no (the rewrite removed those tokens), skip.
    """
    # Macro-atomic tokenization: ALL-CAPS macro invocations are single
    # atomic tokens (their own text — RR-N-05) so substitution anchors
    # can't match inside macros.
    bt = _tokenize_with_macros(base)
    ct = _tokenize_with_macros(current)
    rt = _tokenize_with_macros(replayed)
    # RR57-58: the RAW op table (RR31-F1's law, token_disjoint's
    # own) — the old normalized compare folded NULL→nullptr /
    # and→&& to EQUAL, so the mechanical side's equivalence-class
    # substitutions were invisible to the ops, never reapplied onto
    # the rewrite, and silently half-lost in an accepted merge.
    # Classification AND splice both consume the raw table; the
    # fold flag is token_disjoint's lint-only early decline (an
    # equivalence-only side here IS the mechanical side — the
    # rule's whole point).
    cur_ops, _ = _raw_ops_with_folds(bt, ct)
    rep_ops, _ = _raw_ops_with_folds(bt, rt)
    if not cur_ops or not rep_ops:
        return None
    # Decline delete-side conflicts (one side empty): a deletion is not a
    # mechanical substitution, and the empty side produces a degenerate merge.
    if not current.strip() or not replayed.strip():
        return None

    cur_mech = _is_mechanical_side(cur_ops, len(bt), base, current)
    rep_mech = _is_mechanical_side(rep_ops, len(bt), base, replayed)
    # Require exactly one mechanical side.
    if cur_mech == rep_mech:
        return None

    # Modify/delete span guard (the r10 blind-spot family): when one side
    # DELETED a base line that the other side CHANGED, the conflict is
    # genuine — reapplying the mechanical transform here drops the other
    # side's edit and can over-apply the transformation past its anchor
    # (the span-intersection shape zealous_merge already declines). Uses
    # _base_removed_lines, not _base_deleted_lines: a deletion hidden
    # inside a replace opcode (net line loss) must count too.
    _bl = base.split("\n")
    _cur_del = _base_removed_lines(_bl, current.split("\n"))
    _rep_del = _base_removed_lines(_bl, replayed.split("\n"))
    if (_cur_del & _base_changed_lines(_bl, replayed.split("\n"))) or (
            _rep_del & _base_changed_lines(_bl, current.split("\n"))):
        return None

    if cur_mech:
        mech_ops, sem_text, mech_toks = cur_ops, replayed, ct
    else:
        mech_ops, sem_text, mech_toks = rep_ops, current, rt

    # Anchor-scoped reapplication (r10): a mechanical op may only be
    # applied at the base-token position that SURVIVED into the semantic
    # side — never at a look-alike token sequence elsewhere. The previous
    # content-anywhere search grafted substitutions onto unrelated
    # identical tokens when the rewrite had deleted the op's true anchor
    # position (fabricating LINE1 from the 'line' inside line1 while the
    # actual anchor, line3's 'line', was gone).
    #
    # Ops are scoped via a base->semantic token alignment: an op applies
    # only when every base token of its anchor sits inside an `equal`
    # region (mapped to the semantic position); insertions (i1==i2) have
    # no base anchor to scope and are skipped, as before — the rewrite's
    # decision to drop that content stands (the tree still compiles
    # without it; clickhouse-0024's cast-insertion precedent).
    # RR13-02: the SAME macro-aware tokenizer as every 'bt' in this
    # family — a macro call in sem_text split into 6 plain tokens
    # while the base carried it atomic broke SequenceMatcher
    # alignment, rejecting valid mechanical reapplications.
    sem_toks = _tokenize_with_macros(sem_text)
    import difflib as _dl_align
    _pos_map: dict[int, int] = {}
    for _tag, _a1, _a2, _b1, _b2 in _dl_align.SequenceMatcher(
            None, bt, sem_toks, autojunk=False).get_opcodes():
        if _tag == "equal":
            for _k in range(_a2 - _a1):
                _pos_map[_a1 + _k] = _b1 + _k

    applied = list(sem_toks)  # mutable copy
    applied_count = 0
    # Apply in DESCENDING base order: an edit shifts semantic positions
    # after it, so later-in-file edits go first and the earlier pos_map
    # entries stay valid.
    for i1, i2, repl in sorted(mech_ops, key=lambda op: -op[0]):
        if i1 == i2:
            # RR51-18 + RR52-01/03/06: the pure-insertion skip is
            # deliberate (the rewrite's decision to drop that
            # content stands — clickhouse-0024's cast-insertion
            # precedent) but was never journaled and is invisible to
            # every validator (intent_coverage is entity-granular; a
            # dropped statement changes no entity and adds no word
            # token). Journal every skip on the declines channel.
            # DECLINE the whole rule for statement-grade novelty —
            # the completed law lives in
            # _insertion_declines_mechanical_reapply (comment-only by
            # raw line, sequence-contiguous carried, and the
            # language-class statement-grade signal: `;` for
            # terminator languages, novel word content alone for the
            # terminator-free class where no token ever carries `;`).
            if declines is not None:
                declines.append((
                    "mechanical_reapply_insertion_skipped",
                    {"inserted": "".join(repl)[:80]}))
            if _insertion_declines_mechanical_reapply(
                    "".join(repl), repl, sem_toks, lang):
                return None
            continue  # pure insertion — no base anchor to scope to
        # RR52-05's collateral guard (the ambiguous-anchor law the
        # clickhouse-0024 pin has always named, unreachable before the
        # version-suffix pairing routed this shape here): a
        # substitution op whose base anchor sequence occurs MORE THAN
        # ONCE in the semantic side must NOT graft — the alignment
        # picks ONE occurrence and half-applies the rename (probed:
        # `auto inner_ref = make_column_v2(ctx);` beside a still-
        # `column->get_ref()` use — a broken reference in an ACCEPTED
        # merge). Skip + journal (the RR51-18 visibility law); the
        # safe ops still apply.
        sem_pos = [_pos_map.get(_i) for _i in range(i1, i2)]
        if any(_p is None for _p in sem_pos):
            # RR55-06 (RR51-18's visibility law at the reorder RR53-04
            # landed): this skip sat BEFORE the journaled
            # ambiguous-anchor skip, so an anchor that was BOTH
            # non-surviving and ambiguous vanished silently — journal
            # the lost-region skip on the same channel.
            if declines is not None:
                declines.append((
                    "mechanical_reapply_anchor_region_lost",
                    {"anchor": "".join(bt[i1:i2])[:60]}))
            continue  # anchor region didn't survive the rewrite — skip
        _lo, _hi = sem_pos[0], sem_pos[-1] + 1
        # RR53-04: the ORIGINAL ambiguity count spanned the WHOLE
        # semantic text, so a benign UNIFORM rename (x→y at two use
        # sites, the mechanical side renaming every occurrence it
        # intended) declined alongside the true hazard. The scoped
        # law: the anchor is ambiguous iff it occurs in the semantic
        # side OUTSIDE this op's mapped span AND is ABSENT from the
        # mechanical side's own text — occurrences the mechanical
        # side deliberately left (probed: `use(y); use(y); return x;`
        # keeps `x`) are that side's intent, not a half-rename;
        # occurrences that exist ONLY in the rewrite's new content
        # (make_column's `column->get_ref()` beside the renamed
        # declaration) are the reference-breaking hazard.
        # RR55-03: the escape cannot tell a deliberate non-binding
        # leftover (`return x`) from the DECLARATION the mechanical
        # side kept beside a renamed use (`use(y);` with `int x`
        # staying) — that half-rename composes HERE (an orphaned y),
        # and the identifier leg's law B declines it at the ladder
        # gates (both token_disjoint and this rule's result pass
        # through `_identifier_inconsistent` before acceptance): the
        # deliberate deferral, not a binding-aware escape — the
        # binding-aware form would re-decline RR53-04's own uniform
        # geometry (its kept `int x` head IS a binding occurrence).
        _anchor = bt[i1:i2]
        _span = i2 - i1
        _outside = any(
            sem_toks[_k:_k + _span] == _anchor
            for _k in range(len(sem_toks) - _span + 1)
            if not (_lo <= _k and _k + _span <= _hi))
        if (_anchor and _outside
                and not _token_seq_carried(_anchor, mech_toks)):
            if declines is not None:
                declines.append((
                    "mechanical_reapply_ambiguous_anchor_skipped",
                    {"anchor": "".join(_anchor)[:60]}))
            continue
        if applied[_lo:_hi] != bt[i1:i2]:
            continue  # alignment drift — defensive content verification
        applied[_lo:_hi] = repl
        applied_count += 1

    if applied_count == 0:
        return None  # nothing was applicable → no improvement over semantic side

    return _detokenize(applied)


# Directional lint substitutions: apply the mechanical side's lint transforms
# directly to the refactor side's text. Unlike _TOKEN_EQUIV (which is for
# COMPARISON only), this is for APPLICATION — it rewrites old → new. Used when
# mechanical_reapply_merge declines because base anchors didn't survive the
# refactor (the refactor restructured or removed the base text).
_LINT_TRANSFORMS: list[tuple[str, str]] = [
    ("NULL", "nullptr"),
    ("TRUE", "true"),
    ("FALSE", "false"),
    ("and", "&&"),
    ("or", "||"),
    ("not", "!"),
    ("not_eq", "!="),
    ("bitand", "&"),
    ("bitor", "|"),
    ("xor", "^"),
    ("compl", "~"),
    ("and_eq", "&="),
    ("or_eq", "|="),
    ("xor_eq", "^="),
]


def _apply_lint_transforms(
    text: str, transforms: list[tuple[str, str]],
) -> str:
    """Apply directional lint substitutions with word-boundary matching.

    Each (old, new) pair replaces whole-word occurrences of ``old`` with
    ``new``. Word boundaries prevent partial matches (``Anderson`` won't
    match ``and``). Only fires when ``old`` is not already in ``new`` form.

    RR28-06 (RF-686): the rewrite is syntax-aware — string-literal and
    comment interiors are never touched. The old raw ``re.sub`` rewrote
    every word-boundary occurrence on the WHOLE text: ``and``/``or``/
    ``not`` are C++ alternative tokens AND English words, so a lint-side
    pass silently rewrote the refactor side's ``"read or write"`` to
    ``"read || write"`` (compilation-insensitive, the behavior change
    ships) and corrupted comments the same way. The transforms are C++
    alternative tokens — the mask runs in the C++ comment style.
    """
    from capybase.brace_utils import sub_word_boundary_literal
    result = text
    for old, new in transforms:
        if old == new:
            continue
        result = sub_word_boundary_literal(
            result, old, new, language="cpp")
    return result


def _try_lint_transform(base: str, current: str, replayed: str) -> str | None:
    """When one side is a refactor and the other is a mechanical lint pass,
    apply the lint transforms directly to the refactor side's text.

    Unlike ``_try_mechanical_reapply_merge``, this rule does NOT require base
    anchors to survive — it applies known-safe lint substitutions (NULL→nullptr,
    and→&&, etc.) directly to the refactor text using word-boundary matching.

    Two detection paths:
    1. Mechanical-side classification (via _is_mechanical_side) — conservative,
       works for small conflicts.
    2. Frequency-based detection — scans both sides' diffs for repeated known
       lint substitutions. If the same transform appears at least
       ``_LINT_TRANSFORM_MIN_FREQ`` times in one side, it's a lint pass
       regardless of total op count. This handles large
       refactor-vs-lint conflicts (e.g. nlohmann-0020) where the conservative
       _is_mechanical_side guards reject the lint side because the total
       number of ops exceeds their thresholds.

    Returns the transformed semantic text, or None to defer.
    """
    bt = _tokenize_with_macros(base)
    ct = _tokenize_with_macros(current)
    rt = _tokenize_with_macros(replayed)
    # RR13-03: RAW ops — the normalized diff folds every lint
    # transform to equality (each _LINT_TRANSFORM is a _TOKEN_EQUIV
    # pair), leaving a lint side's ops EMPTY and Path 1 dead for
    # small lint conflicts (only the >=5 frequency path ever fired).
    cur_ops = _raw_token_change_ops(bt, ct)
    rep_ops = _raw_token_change_ops(bt, rt)
    # Note: don't bail when one side has no NORMALIZED ops — token equivalence
    # normalization (and→&&, NULL→nullptr) can make a side's changes invisible.
    # The frequency-based path (below) uses raw un-normalized ops which will
    # detect these. Only bail when BOTH sides are truly unchanged.
    if not cur_ops and not rep_ops:
        return None

    # Path 1: mechanical-side classification (original path)
    cur_mech = _is_mechanical_side(cur_ops, len(bt), base, current)
    rep_mech = _is_mechanical_side(rep_ops, len(bt), base, replayed)
    if cur_mech != rep_mech:
        # the contract is the semantic text and the mechanical opcodes:
        # the mechanical side's TEXT is never read below (its transforms
        # are re-derived from mech_ops and applied to the OTHER side)
        if cur_mech:
            sem_text = replayed
            mech_ops = cur_ops
        else:
            sem_text = current
            mech_ops = rep_ops
        detected_transforms = _detect_lint_transforms_from_ops(
            mech_ops, bt)
        if detected_transforms:
            result = _apply_lint_transforms(sem_text, detected_transforms)
            if result != sem_text:
                return result

    # Path 2: frequency-based detection — handles large conflicts where
    # _is_mechanical_side rejects both sides (too many ops). The ops are
    # already RAW (the RR13-03 helper: a diff through _norm_tokens maps
    # and→&&, making lint transforms invisible) — the same table feeds
    # both paths, no second diff.
    cur_transforms = _detect_lint_transforms_from_ops(cur_ops, bt)
    rep_transforms = _detect_lint_transforms_from_ops(rep_ops, bt)
    # Count how many times each transform appears
    from collections import Counter
    cur_counts = Counter(cur_transforms)
    rep_counts = Counter(rep_transforms)
    # If one side has a lint transform appearing at least
    # _LINT_TRANSFORM_MIN_FREQ times, it's the lint side
    cur_dominant = sum(
        1 for t, c in cur_counts.items() if c >= _LINT_TRANSFORM_MIN_FREQ)
    rep_dominant = sum(
        1 for t, c in rep_counts.items() if c >= _LINT_TRANSFORM_MIN_FREQ)
    if cur_dominant > 0 and rep_dominant == 0:
        # Current is the lint side, replayed is the refactor
        detected = list(set(cur_transforms))
        result = _apply_lint_transforms(replayed, detected)
        if result != replayed:
            return result
    elif rep_dominant > 0 and cur_dominant == 0:
        # Replayed is the lint side, current is the refactor
        detected = list(set(rep_transforms))
        result = _apply_lint_transforms(current, detected)
        if result != current:
            return result

    return None


def _try_file_level_lint(
    base: str, current: str, replayed: str,
    file_transforms: list[tuple[str, str]],
) -> str | None:
    """Apply file-level lint transforms to whichever side is the refactor.

    Called when the FILE-level analysis detected a lint pass (e.g. 17 and→&&
    changes across 6 regions). Each individual unit may have too few changes
    to meet the per-unit frequency threshold, but the aggregate count confirms
    a file-wide lint pass.

    Determines which side is the lint side by counting how many of the
    file-level transforms appear in each side's raw diff vs base. The side
    with more transform applications is the lint side; the other is the
    refactor side (apply transforms to it).
    """
    bt = _tokenize_with_macros(base)
    ct = _tokenize_with_macros(current)
    rt = _tokenize_with_macros(replayed)
    cur_raw_ops = _raw_token_change_ops(bt, ct)
    rep_raw_ops = _raw_token_change_ops(bt, rt)
    cur_transforms = _detect_lint_transforms_from_ops(cur_raw_ops, bt)
    rep_transforms = _detect_lint_transforms_from_ops(rep_raw_ops, bt)
    cur_set = set(t for t in cur_transforms if t in file_transforms)
    rep_set = set(t for t in rep_transforms if t in file_transforms)
    # The lint side has MORE of the file-level transforms applied.
    # The refactor side has FEWER (it may have picked up some incidentally).
    if len(cur_set) > len(rep_set):
        # Current is the lint side, replayed is the refactor.
        result = _apply_lint_transforms(replayed, file_transforms)
        if result != replayed:
            return result
    elif len(rep_set) > len(cur_set):
        # Replayed is the lint side, current is the refactor.
        result = _apply_lint_transforms(current, file_transforms)
        if result != current:
            return result
    elif cur_set == rep_set and cur_set:
        # Both sides applied the same transforms (or same count). Fall back:
        # try applying to whichever side has FEWER total raw changes (the
        # "simpler" side is more likely the refactor — it changed less).
        if len(cur_raw_ops) <= len(rep_raw_ops):
            result = _apply_lint_transforms(current, file_transforms)
            if result != current:
                return result
        else:
            result = _apply_lint_transforms(replayed, file_transforms)
            if result != replayed:
                return result
    return None


def detect_file_level_lint_transforms(units) -> list[tuple[str, str]]:
    """Scan ALL units for repeated lint substitutions across the file.

    Aggregates transform frequency across every unit's diff. If a known-safe
    lint transform appears ≥5 times total across the file, it's promoted to a
    file-level transform applied to every unit's refactor side. This catches
    the pattern where each unit has only 2-3 and→&& changes (below the per-unit
    threshold) but the file has 17 total (clearly a lint pass).

    Returns a deduplicated list of (old, new) transform pairs.
    """
    from collections import Counter

    transform_counts: Counter[tuple[str, str]] = Counter()
    for unit in units:
        refined = unit.refined_sides
        if refined is not None:
            current, base, replayed = refined
        else:
            current = unit.current.text or ""
            base = unit.base.text or ""
            replayed = unit.replayed.text or ""
        bt = _tokenize_with_macros(base)
        ct = _tokenize_with_macros(current)
        rt = _tokenize_with_macros(replayed)
        cur_raw_ops = _raw_token_change_ops(bt, ct)
        rep_raw_ops = _raw_token_change_ops(bt, rt)
        # RR39-12: the aggregator joins RR29-72's corroboration law —
        # the base tokens ride BOTH legs (the law's own docstring:
        # matching the replacement alone let "a single unrelated edit
        # (flag = 1 → flag = true) fabricate ('TRUE', 'true')" — and
        # five such unrelated edits across a file's units promoted
        # the fabrication to the file-level set, which then rewrote
        # every whole-word TRUE in otherwise-untouched text).
        for t in _detect_lint_transforms_from_ops(cur_raw_ops, bt):
            transform_counts[t] += 1
        for t in _detect_lint_transforms_from_ops(rep_raw_ops, bt):
            transform_counts[t] += 1
    # ≥5 total across the file → lint pass
    return [
        t for t, c in transform_counts.items()
        if c >= _LINT_FILE_TRANSFORM_MIN_FREQ
    ]


def _detect_lint_transforms_from_ops(
    ops: list[tuple[int, int, list[str]]],
    base_toks: list[str] | None = None,
) -> list[tuple[str, str]]:
    """Extract known lint transforms from token change ops.

    Returns a list of (old, new) pairs where the replacement matches a
    known lint transform. May contain duplicates (for frequency counting).

    RR29-72: when ``base_toks`` is supplied, the op's BASE span must
    join to the ``old`` side too — matching the replacement alone let
    a single unrelated edit (flag = 1 → flag = true) fabricate
    ("TRUE", "true") and Path 1 rewire every whole-word TRUE in the
    otherwise-untouched text.
    """
    detected: list[tuple[str, str]] = []
    for _i1, _i2, repl in ops:
        new_text = "".join(repl).strip()
        old_text = ("".join(base_toks[_i1:_i2]).strip()
                    if base_toks is not None else None)
        for old, new in _LINT_TRANSFORMS:
            if new_text == new and (
                    old_text is None or old_text == old):
                detected.append((old, new))
    return detected


# ---------------------------------------------------------------------------
# Partial-disjoint merge: resolve independent parts, shrink the conflict
# ---------------------------------------------------------------------------

# Maximum number of base lines BOTH sides changed for partial_disjoint_merge
# to engage. When the overlap exceeds this, the conflict is genuinely entangled
# and must go to the LLM. The C++ corpus analysis showed 1-3 overlapping lines
# (typically a function signature or return type) is the sweet spot.
PARTIAL_DISJOINT_MAX_OVERLAP = 5


def _try_partial_disjoint_merge(
    base: str, current: str, replayed: str,
    lang: "str | None" = None,
) -> "str | StructuralResolution | None":
    """Resolve a conflict with a small overlap core + disjoint tails.

    RR51-13 (RF-948): ``lang`` threads into EVERY _normalize call the
    ladders make — the one-arg form collapses leading whitespace, so in
    an indentation-semantic language a scope-moving side read as
    "unchanged" and the zone ladder shipped the other side as a
    one-sided pick (probed: a Python dedent silently dropped in a
    complete resolution). Mirrors the threading rules 2/3 already do.

    Fires when ``token_disjoint`` declined because both sides changed the same
    1-3 base lines (e.g. both modified a function signature), but the rest of
    the block has only one-sided or disjoint edits. Decomposes the conflict
    into three zones:

    - **Pre-overlap zone**: base lines before the overlap. Only one side
      changed each line → deterministic splice.
    - **Overlap core**: the 1-3 base lines both sides changed. Try concession
      logic (one side's edit equals base → take the other); if that fails,
      take the current (upstream) side's version as the conservative default.
    - **Post-overlap zone**: base lines after the overlap → same deterministic
      splice.

    Returns the merged text, or None when the overlap exceeds
    :data:`PARTIAL_DISJOINT_MAX_OVERLAP` or the zones can't be cleanly
    partitioned. The splice is safe by construction: the tails have no
    conflicting changes, and the core's conservative default is validated by
    Phase B's compiler check.
    """
    base_lines = base.split("\n")
    cur_lines = current.split("\n")
    rep_lines = replayed.split("\n")

    cur_changed = _base_changed_lines(base_lines, cur_lines)
    rep_changed = _base_changed_lines(base_lines, rep_lines)
    overlap = sorted(cur_changed & rep_changed)

    if not overlap or len(overlap) > PARTIAL_DISJOINT_MAX_OVERLAP:
        return None

    # The overlap region may have gaps (non-contiguous overlapping lines).
    # Only fire when the overlap is a single contiguous run — multiple
    # scattered overlap points indicate a more entangled conflict.
    if len(overlap) > 1:
        expected = list(range(overlap[0], overlap[0] + len(overlap)))
        if overlap != expected:
            return None

    overlap_start = overlap[0]
    overlap_end = overlap[-1] + 1  # exclusive

    # Partition into zones. For the pre/post zones, we need to reconstruct
    # each side's version of those base lines so we can pick the changed one.
    # Walk the opcodes to map base ranges → side ranges.
    #
    # Straddle guard: a replace opcode whose base span crosses a zone boundary
    # (e.g. base[0:2] when the zone is [0,1)) would be emitted into BOTH zones,
    # duplicating content. We detect this and signal the caller to decline.
    _straddled = [False]  # mutable closure flag

    def _zone_text(side_lines: list[str], z_start: int, z_end: int, *,
                   ins_at_start: bool = False,
                   ins_at_end: bool = False) -> str:
        """Reconstruct ``side_lines`` for base range [z_start, z_end).

        Sets the _straddled flag if a replace opcode's base span crosses the
        zone boundary — the caller must check this and decline.

        RR-F-20: a pure insertion's base slice is EMPTY (i1 == i2 == k)
        — the old shared condition demanded STRICT z_start < k < z_end,
        so insertions at the four boundary points (0, overlap_start,
        overlap_end, len(base)) matched NO zone and silently dropped.
        The closedness flags assign every insertion point to EXACTLY
        one zone: pre [0, S), core [S, E] (owns both boundaries),
        post (E, N].
        """
        matcher = line_matcher(base_lines, side_lines)
        out: list[str] = []
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "equal":
                # Map base [i1,i2) → side [j1,j2). Emit the portion in [z_start,z_end).
                lo = max(i1, z_start)
                hi = min(i2, z_end)
                if lo < hi:
                    offset = lo - i1
                    out.extend(side_lines[j1 + offset : j1 + offset + (hi - lo)])
            elif tag == "insert":
                if ((i1 > z_start or (ins_at_start and i1 == z_start))
                        and (i1 < z_end or (ins_at_end and i1 == z_end))):
                    out.extend(side_lines[j1:j2])
            elif tag == "replace":
                # If the replace overlaps the zone, emit the side's version.
                if i1 < z_end and i2 > z_start:
                    # Straddle check: the opcode's base span crosses a zone
                    # boundary. Splitting the replacement proportionally is
                    # unreliable (we don't know which side lines map to which
                    # base lines within a replace). Decline the whole merge.
                    if i1 < z_start or i2 > z_end:
                        _straddled[0] = True
                        return ""
                    out.extend(side_lines[j1:j2])
            elif tag == "delete":
                pass  # deleted lines don't appear in the side's zone
        return "\n".join(out)

    # Pre-overlap zone: base[0 : overlap_start]
    pre_cur = _zone_text(cur_lines, 0, overlap_start, ins_at_start=True)
    pre_rep = _zone_text(rep_lines, 0, overlap_start, ins_at_start=True)
    pre_base = "\n".join(base_lines[:overlap_start])

    # Post-overlap zone: base[overlap_end :]
    post_cur = _zone_text(cur_lines, overlap_end, len(base_lines),
                          ins_at_end=True)
    post_rep = _zone_text(rep_lines, overlap_end, len(base_lines),
                          ins_at_end=True)
    post_base = "\n".join(base_lines[overlap_end:])

    # Overlap core: both sides' versions of base[overlap_start:overlap_end]
    core_cur = _zone_text(cur_lines, overlap_start, overlap_end,
                          ins_at_start=True, ins_at_end=True)
    core_rep = _zone_text(rep_lines, overlap_start, overlap_end,
                          ins_at_start=True, ins_at_end=True)
    core_base = "\n".join(base_lines[overlap_start:overlap_end])

    # Straddle guard: if any _zone_text call detected a replace opcode
    # crossing a zone boundary, decline — proportional splitting is
    # unreliable and would duplicate content. (Fixes a defect where a
    # one-sided edit spanning the pre/core boundary was emitted into both.)
    if _straddled[0]:
        return None

    # Resolve each zone.
    # Pre/post zones: deterministic — pick whichever side changed (or base if
    # neither changed). Use the same _normalize comparison as one_sided_change.
    def _resolve_zone(
            base_z: str, cur_z: str, rep_z: str) -> "str | None":
        cur_diff = _normalize(cur_z, lang) != _normalize(base_z, lang)
        rep_diff = _normalize(rep_z, lang) != _normalize(base_z, lang)
        if cur_diff and not rep_diff:
            return cur_z
        if rep_diff and not cur_diff:
            return rep_z
        if not cur_diff and not rep_diff:
            return base_z
        # Both changed — the same ladder as the core: disjoint, then
        # zealous. RR13-02: the old `else cur_z` fallback SILENTLY
        # DROPPED replayed's zone edits while claiming the conflict
        # resolved (the preservation cardinal sin) — an unreconcilable
        # both-changed zone now declines the whole rule so the LLM
        # (or escalation) decides with both sides visible.
        sub = _try_disjoint_merge(base_z, cur_z, rep_z)
        if sub is None:
            sub = _try_zealous_merge(base_z, cur_z, rep_z)
        return sub

    pre_resolved = _resolve_zone(pre_base, pre_cur, pre_rep)
    post_resolved = _resolve_zone(post_base, post_cur, post_rep)
    if pre_resolved is None or post_resolved is None:
        return None

    # Overlap core: try concession logic first (normalize-based).
    if _normalize(core_cur, lang) == _normalize(core_base, lang):
        core_resolved = core_rep  # current conceded → take replayed
    elif _normalize(core_rep, lang) == _normalize(core_base, lang):
        core_resolved = core_cur  # replayed conceded → take current
    elif _normalize(core_cur, lang) == _normalize(core_rep, lang):
        core_resolved = core_cur  # agreed → take either
    else:
        # Concession logic failed. Try zealous_merge on the core — it handles
        # the per-line agreed/conceded case at exact-equality granularity,
        # catching multi-line cores where SOME lines agreed and others didn't.
        zealous = _try_zealous_merge(core_base, core_cur, core_rep)
        if zealous is not None:
            core_resolved = zealous
        else:
            # Genuine two-sided conflict in the core. We can't resolve it
            # deterministically. Only emit a deferred_core when the
            # deterministic tails have real content — otherwise the whole
            # conflict is the core and there's nothing to decompose (the
            # rule would just be picking one side, silently dropping the
            # other's intent). Require at least one non-empty tail zone.
            has_tails = bool(pre_resolved.strip()) or bool(post_resolved.strip())
            if not has_tails:
                return None  # no decomposition value; defer to the LLM
            # Degenerate-core guard: a deferred core with no resolvable
            # content (both side texts empty) has nothing for the LLM to
            # resolve — assembling without the core IS the resolution.
            if not core_cur.strip() and not core_rep.strip():
                parts = [p for p in [pre_resolved, post_resolved] if p]
                _assembled = "\n".join(parts)
                if _identifier_inconsistent(
                        base, current, replayed, _assembled, lang):
                    return None  # RR53-08: orphaned name in the tails
                return StructuralResolution(
                    rule="partial_disjoint_merge",
                    text=_assembled,
                )
            core_resolved = core_cur  # conservative default; patched by LLM
            parts = [p for p in [pre_resolved, core_resolved, post_resolved] if p]
            # Record the core's character offset in the assembled text. The
            # orchestrator splices the LLM-resolved core back at this offset;
            # searching for core_cur is unsafe (it may recur in the tails).
            core_offset = len(pre_resolved) + (1 if pre_resolved else 0)
            return StructuralResolution(
                rule="partial_disjoint_merge",
                text="\n".join(parts),
                deferred_core=(core_base, core_cur, core_rep),
                deferred_core_offset=core_offset,
            )

    # Assemble the full resolution.
    parts = [p for p in [pre_resolved, core_resolved, post_resolved] if p]
    _full = "\n".join(parts)
    if _identifier_inconsistent(base, current, replayed, _full, lang):
        return None  # RR53-08: orphaned name — decline to the LLM
    return _full



# ---------------------------------------------------------------------------
# Easy-merge union rules (the insertion-union gap every prior rule declines)
# ---------------------------------------------------------------------------
#
# These resolve the common "both sides appended distinct items to a collection"
# shapes with a deterministic ordering (current-appends, then replayed-appends).
# A wrong guess still fails the validation pipeline and falls through, so the
# opinionated ordering is safe. Each rule is a pure ``str | None`` function.


#: Keywords/punctuation that signal REAL CODE (not prose). If any appears in the
#: changed lines, the prose value-resolution rule declines — it must not pick
#: one side's code over the other's without understanding semantics.
_CODE_SIGNALS = frozenset({
    "fn", "def", "func", "function", "fun", "struct", "class", "impl",
    "enum", "trait", "interface", "module", "pub", "private", "public",
    "static", "const", "let", "var", "import", "use", "package",
    "return", "if", "else", "for", "while", "match", "switch", "case",
    "async", "await", "yield", "try", "catch", "throw", "raise",
})
#: The line budget for the prose rule — a "value bump" is small (a header, a
#: version line, a date). Larger regions are structural changes, not value bumps.
_TEXT_VALUE_MAX_LINES = 8

#: Code languages where the prose rule must NOT fire (a ``x = 1`` value bump in
#: a .py file is a real assignment, not prose). Markdown/text/yaml/toml/None
#: (unknown) qualify for the prose rule.

_CODE_LANGUAGES_FOR_TEXT_RULE = _lang_any_of(
    "python", "rust", "javascript", "typescript", "go", "java",
    "c", "cpp", "csharp", "kotlin", "swift", "scala", "dart",
)


def _try_generalized_mini_conflict(
    base: str, current: str, replayed: str,
    lang: "str | None" = None,
) -> StructuralResolution | None:
    """Generalized mini-conflict extraction: shrink a conflict to its ambiguous
    core by resolving provably deterministic regions (identical lines, one-sided
    additions, agreed deletions), then emit a deferred_core for the remaining
    ambiguous regions.

    Unlike ``_try_partial_disjoint_merge`` (which requires ≤5 overlap lines and
    a single contiguous core), this rule handles arbitrary conflict sizes and
    multiple disjoint overlap regions. It merges all ambiguous regions into a
    single deferred core, separated by deterministic tails as read-only context.

    Conservative by design — only resolves regions that are provably safe:
    - Lines identical in all sides (or both sides agree on the change)
    - Lines only one side changed (the other kept base verbatim)
    - Lines both sides deleted (agreed deletion)
    Everything else stays in the core for the LLM.

    Returns a StructuralResolution:
    - With ``text`` set and ``deferred_core=None``: fully deterministic (no
      LLM call needed — all regions were provably safe)
    - With ``text`` and ``deferred_core`` set: deterministic tails assembled,
      core deferred for LLM resolution
    - None: no shrinking was possible or side-intent would be lost
    """
    # RR39-24 carry (the review pass): the side grids ride the same
    # cells the disjoint rule uses — splitlines silently rewrote every
    # CRLF ending to LF and this rule's rejoin then shipped the splice
    # whole-file LF (the file's own other rules are the internal
    # inconsistency); cells keep their own \r, the rejoin restores
    # the terminator via _restore_trailing_newline.
    base_lines = _split_cells_pop_terminator(base or "")
    cur_lines = _split_cells_pop_terminator(current or "")
    rep_lines = _split_cells_pop_terminator(replayed or "")
    if not base_lines:
        return None  # empty base → nothing to classify

    # Only fire on conflicts large enough that shrinking would help.
    # Small conflicts (<10 non-blank lines total) should go directly to
    # the LLM — the mini-conflict overhead isn't worth it.
    total_nb = sum(
        1 for t in (base, current, replayed)
        for ln in (t or "").split("\n") if ln.strip()
    )
    if total_nb < 10:
        return None

    # Classify each base line's fate in both sides via opcodes.
    cur_changed = _base_changed_lines(base_lines, cur_lines)
    rep_changed = _base_changed_lines(base_lines, rep_lines)
    cur_deleted = _base_deleted_lines(base_lines, cur_lines)
    rep_deleted = _base_deleted_lines(base_lines, rep_lines)

    # Walk base lines, classifying into deterministic (tail) vs ambiguous (core).
    # Build a list of segments: ("det", text) or ("amb", base_range, cur_range, rep_range)
    # For deterministic regions, resolve them immediately (pick the changed side).
    tail_parts: list[str] = []  # accumulated deterministic tail text
    core_parts: list[tuple[str, str, str]] = []  # (base, current, replayed) per core
    # Track side-specific additions that fall between base lines (inserts)
    # via a walk of both opcodes simultaneously.

    # Build per-base-line classification
    n = len(base_lines)
    # For each base line index, determine: is it ambiguous?
    ambiguous_indices: list[int] = []
    for i in range(n):
        in_cur_changed = i in cur_changed
        in_rep_changed = i in rep_changed
        if in_cur_changed and in_rep_changed:
            # Both sides changed this line → ambiguous
            ambiguous_indices.append(i)
        # else: deterministic (at most one side changed it)

    if not ambiguous_indices:
        # All lines are deterministic! Resolve via _try_disjoint_merge.
        merged = _try_disjoint_merge(base, current, replayed)
        if merged is not None:
            # Verify side-intent coverage
            cov = intent_coverage_score(merged, base, current, replayed)
            if cov >= 0.5 and not _identifier_inconsistent(
                    base, current, replayed, merged, lang):
                return StructuralResolution(rule="mini_conflict_deterministic", text=merged)
        # Fall through: alignment-aware line-by-line resolution. Positional
        # indexing (cur_lines[i]) misaligns the moment a side deleted or
        # inserted lines — the r40 modify/delete class: replayed's deletion
        # shifted every later line up and the positional walk silently
        # dropped the line current kept.
        if cur_deleted != rep_deleted:
            # A base line deleted by exactly one side is a genuine
            # modify/delete conflict — not deterministically resolvable;
            # decline so the LLM (or escalation) decides.
            return None
        _cur_fates = _side_line_fates(base_lines, cur_lines)
        _rep_fates = _side_line_fates(base_lines, rep_lines)
        if _cur_fates is None or _rep_fates is None:
            return None
        _cur_repl, _cur_ins = _cur_fates
        _rep_repl, _rep_ins = _rep_fates
        resolved_lines: list[str] = []
        for i in range(n):
            resolved_lines.extend(_cur_ins.get(i, []))
            resolved_lines.extend(_rep_ins.get(i, []))
            if i in _cur_repl:
                resolved_lines.append(_cur_repl[i])
            elif i in _rep_repl:
                resolved_lines.append(_rep_repl[i])
            else:
                resolved_lines.append(base_lines[i])
        resolved_lines.extend(_cur_ins.get(n, []))
        resolved_lines.extend(_rep_ins.get(n, []))
        result_text = _restore_trailing_newline(
            "\n".join(resolved_lines), base, current, replayed)
        cov = intent_coverage_score(result_text, base, current, replayed)
        if cov >= 0.5 and not _identifier_inconsistent(
                base, current, replayed, result_text, lang):
            return StructuralResolution(rule="mini_conflict_deterministic", text=result_text)
        return None  # side-intent dropped — unsafe (or an orphaned name: RR53-08)

    # There ARE ambiguous lines. Find maximal contiguous runs.
    amb_runs: list[tuple[int, int]] = []  # (start, end_inclusive)
    start = ambiguous_indices[0]
    prev = start
    for idx in ambiguous_indices[1:]:
        if idx == prev + 1:
            prev = idx
        else:
            amb_runs.append((start, prev))
            start = idx
            prev = idx
    amb_runs.append((start, prev))

    # If ALL base lines are ambiguous (no deterministic tails), the
    # mini-conflict pass provides no value — the entire conflict is the core.
    # Decline and let the LLM handle it.
    total_ambiguous = sum(e - s + 1 for s, e in amb_runs)
    if total_ambiguous >= n:
        return None

    # RR-F-19: the extraction below resolved base lines by POSITIONAL
    # lookup (cur_lines[i]) — misaligned the moment a side inserted or
    # deleted lines (everything after shifts; the walk misattributes
    # tails and drops the inserted content — the sibling branch's r40
    # law, stated in its own comment). Use the fate maps. They decline
    # on deletions and multi-line replaces — those shapes decline HERE
    # too (the LLM's job), never a positional guess.
    cur_fates = _side_line_fates(base_lines, cur_lines)
    rep_fates = _side_line_fates(base_lines, rep_lines)
    if cur_fates is None or rep_fates is None:
        return None
    cur_repl, cur_ins = cur_fates
    rep_repl, rep_ins = rep_fates

    def _resolved(i: int) -> str:
        if i in cur_repl:
            return cur_repl[i]
        if i in rep_repl:
            return rep_repl[i]
        return base_lines[i]

    def _det_lines(lo: int, hi: int) -> list[str]:
        """Resolved deterministic base range [lo, hi): both sides'
        insertions at their anchors, then the resolved line (the
        sibling walk's order)."""
        out: list[str] = []
        for i in range(lo, hi):
            out.extend(cur_ins.get(i, []))
            out.extend(rep_ins.get(i, []))
            out.append(_resolved(i))
        return out

    def _core_side_lines(repl: dict, ins: dict, lo: int, hi: int) -> list[str]:
        """One side's version of the ambiguous run [lo, hi]: in-run
        insertions at their anchors + the 1:1 replacement (base
        fallback). An insertion at the run's start anchor lands inside
        the core (adjacent to contested content); one just past the
        run rides the following tail."""
        out: list[str] = []
        for i in range(lo, hi):
            out.extend(ins.get(i, []))
            out.append(repl.get(i, base_lines[i]))
        return out

    # Build the cores: each ambiguous run's 3-way text (fate-based).
    for amb_start, amb_end in amb_runs:
        core_base = "\n".join(base_lines[amb_start:amb_end + 1])
        core_cur = "\n".join(
            _core_side_lines(cur_repl, cur_ins, amb_start, amb_end + 1))
        core_rep = "\n".join(
            _core_side_lines(rep_repl, rep_ins, amb_start, amb_end + 1))
        core_parts.append((core_base, core_cur, core_rep))

    # If there's only one core, use it directly. If multiple, merge into one.
    if len(core_parts) == 1:
        merged_core_base, merged_core_cur, merged_core_rep = core_parts[0]
    else:
        # Merge multiple cores: concatenate with the deterministic tail lines
        # between them as read-only context. The LLM sees all cores at once.
        # Build the merged core by interleaving cores with their separating tails.
        merged_core_base_parts = []
        merged_core_cur_parts = []
        merged_core_rep_parts = []
        for ci, (cb, cc, cr) in enumerate(core_parts):
            if ci > 0:
                # The deterministic tail between this core and the previous
                prev_end = amb_runs[ci - 1][1] + 1
                this_start = amb_runs[ci][0]
                sep = "\n".join(_det_lines(prev_end, this_start))
                merged_core_base_parts.append(sep)
                merged_core_cur_parts.append(sep)
                merged_core_rep_parts.append(sep)
            merged_core_base_parts.append(cb)
            merged_core_cur_parts.append(cc)
            merged_core_rep_parts.append(cr)
        merged_core_base = "\n".join(merged_core_base_parts)
        merged_core_cur = "\n".join(merged_core_cur_parts)
        merged_core_rep = "\n".join(merged_core_rep_parts)

    # Rebuild: walk all base lines, emitting resolved tail or core_cur marker
    # (RR-F-19: fate-based — insertions at their anchors, replacements by
    # fate, never positional side lookup)
    full_lines: list[str] = []
    # RR13-01: with MULTIPLE cores the merged core carries the
    # separating deterministic lines too — the outer walk must skip
    # the WHOLE span (first run's start through last run's end), or
    # the separators emit twice (once inside the core, once from the
    # loop: probe pre-fix shipped C2/R3 duplicated).
    amb_ranges_set = set()
    if len(amb_runs) > 1:
        amb_ranges_set.update(
            range(amb_runs[0][0], amb_runs[-1][1] + 1))
    else:
        for s, e in amb_runs:
            amb_ranges_set.update(range(s, e + 1))

    # For single core: core_offset = character position of core in full text
    core_char_offset = 0
    core_inserted = False
    for i in range(n):
        if i in amb_ranges_set:
            if not core_inserted:
                # Insert the merged core here
                core_char_offset = len("\n".join(full_lines)) + (1 if full_lines else 0)
                full_lines.extend(merged_core_cur.split("\n"))
                core_inserted = True
            # Skip individual ambiguous lines (they're in the core)
            continue
        # Deterministic line
        full_lines.extend(cur_ins.get(i, []))
        full_lines.extend(rep_ins.get(i, []))
        full_lines.append(_resolved(i))
    full_lines.extend(cur_ins.get(n, []))
    full_lines.extend(rep_ins.get(n, []))

    full_text = "\n".join(full_lines)

    # Side-intent guard: verify the deterministic TAILS preserve additions.
    # The core is deferred to the LLM — we only check that the tails didn't
    # silently drop side-specific additions OUTSIDE the ambiguous region.
    # Build a "tails-only" text (excluding the core) and check coverage.
    tails_only_lines = [
        l for i, l in enumerate(full_lines)
        if not (
            core_char_offset <= sum(len(fl) + 1 for fl in full_lines[:i])
            and sum(len(fl) + 1 for fl in full_lines[:i]) < core_char_offset + len(merged_core_cur)
        )
    ]
    tails_text = "\n".join(tails_only_lines)
    # Compute additions OUTSIDE the ambiguous region as multisets (matching
    # intent_coverage_score's Counter law so thinned duplicates are caught).
    from collections import Counter as _Ctr
    base_ctr = _Ctr(l.strip() for l in base.split("\n") if l.strip())
    cur_added = _Ctr(l.strip() for l in current.split("\n") if l.strip()) - base_ctr
    rep_added = _Ctr(l.strip() for l in replayed.split("\n") if l.strip()) - base_ctr
    core_cur_ctr = _Ctr(l.strip() for l in merged_core_cur.split("\n") if l.strip())
    core_rep_ctr = _Ctr(l.strip() for l in merged_core_rep.split("\n") if l.strip())
    cur_tail_adds = cur_added - core_cur_ctr
    rep_tail_adds = rep_added - core_rep_ctr
    tails_ctr = _Ctr(l.strip() for l in tails_text.split("\n") if l.strip())
    cur_tot = sum(cur_tail_adds.values())
    rep_tot = sum(rep_tail_adds.values())
    cur_tail_cov = sum((cur_tail_adds & tails_ctr).values()) / cur_tot if cur_tot else 1.0
    rep_tail_cov = sum((rep_tail_adds & tails_ctr).values()) / rep_tot if rep_tot else 1.0
    tail_cov = min(cur_tail_cov, rep_tail_cov)
    if tail_cov < 0.5:
        return None  # shrinking dropped side-specific additions from the tails

    # Degenerate/fixpoint guards (RR-F-19 made the extraction
    # fate-based, so the old "slices with BASE indices" misalignment
    # no longer produces these — the guards stay as belts: an empty
    # core has nothing for the LLM to resolve; a non-shrinking core
    # recurses forever (the orchestrator re-runs the full cascade on
    # the core, which re-fires this rule): protobuf-0065 hit the
    # Python recursion limit at 327 levels and wrote a 4.8x-ballooned
    # file. Decline both.
    if not merged_core_cur.strip() and not merged_core_rep.strip():
        _full = _restore_trailing_newline(
            full_text, base, current, replayed)
        if _identifier_inconsistent(base, current, replayed, _full, lang):
            return None  # RR53-08: an orphaned name — never a silent pick
        return StructuralResolution(rule="mini_conflict", text=_full)
    _nb = lambda t: sum(  # noqa: E731 — local, used twice
        1 for ln in (t or "").split("\n") if ln.strip())
    if _nb(merged_core_cur) + _nb(merged_core_rep) >= _nb(current) + _nb(replayed):
        return None  # the core didn't shrink — recursing would not converge

    return StructuralResolution(
        rule="mini_conflict",
        text=_restore_trailing_newline(
            full_text, base, current, replayed),
        deferred_core=(merged_core_base, merged_core_cur, merged_core_rep),
        deferred_core_offset=core_char_offset,
    )


def _try_text_value_resolution(unit: ConflictUnit) -> str | None:
    """Resolve a prose value-bump conflict by taking the lexicographically-later
    value (the 'newer version' heuristic).

    Fires when ALL hold:
    - The conflict's language is NOT a code language (python/rust/js/ts/go/
      java/c/cpp/csharp/kotlin/swift/scala/dart). Markdown, text, yaml,
      toml, and None (unknown) qualify — these are prose/config where a value
      bump is a safe deterministic pick.
    - Each side (base/current/replayed) is ≤ :data:`_TEXT_VALUE_MAX_LINES` lines
      (a value bump, not a structural change).
    - The conflict is NOT code-shaped: no code keyword and no ``;``/``{``/``}``
      in the text (defense in depth even for non-code languages; some YAML/JSON
      has braces and should go through dict_union instead).
    - Both sides differ from base, AND from each other, AND all three tokenize
      to the SAME token count with exactly one contiguous differing token span.
      This is the "same context, one value changed" shape (a version string,
      a date, a URL).

    When all conditions hold, the merge takes the later of current/replayed
    for the differing span (the winner) — semantically for version-like
    spans (_semver_key: ``1.10.0`` beats ``1.9.0``), lexicographically
    for every other prose value. Declines (returns None) otherwise.

    The motivating case: CHANGELOG.md / release-notes prose conflicts (version-
    string bumps) that every code-shaped rule declines and the LLM struggles
    on. These files are classified as language='markdown' (or None for plain
    text), so the language gate admits them while excluding real code
    (``x = 1`` in a .py file).
    """
    _is_version_like = lambda s: bool(re.search(r"\d+\.\d+", s))
    # Language gate: only fire for non-code (prose/config) languages. A .py
    # assignment ``x = 1`` looks like a value bump to the tokenizer but IS code
    # — the language gate excludes it. Markdown/text/yaml/toml/None qualify.
    lang = (unit.language or "").strip().lower()
    if lang in _CODE_LANGUAGES_FOR_TEXT_RULE:
        return None
    # RR-F-22: prefer the diff3-refined (hunk-scoped) triple — the
    # raw base is the WHOLE stage-1 file for marker units, and the
    # size gate below declined every refined-hunk value bump on it.
    _refined = unit.refined_sides
    if _refined is not None:
        current, base, replayed = _refined[0], _refined[1], _refined[2]
    else:
        base = unit.base.text or ""
        current = unit.current.text or ""
        replayed = unit.replayed.text or ""
    # All three sides must be small (a value bump, not a structural change).
    for s in (base, current, replayed):
        if s.count("\n") + 1 > _TEXT_VALUE_MAX_LINES:
            return None
    # Must NOT be code-shaped (defense in depth). Check for code signals.
    combined = (base + " " + current + " " + replayed).split()
    for tok in combined:
        head = re.split(r"[^A-Za-z_]", tok, maxsplit=1)[0]
        if head.lower() in _CODE_SIGNALS:
            return None
    for ch in (";", "{", "}"):
        if ch in base or ch in current or ch in replayed:
            return None
    # The ``=`` operator (assignment) is a strong code signal: ``x = 1`` is a
    # Python/Rust assignment, not a prose value bump. Markdown headings (``===``)
    # or URLs are caught by the 3+ run check below — only a SINGLE ``=`` token
    # (an assignment) triggers the decline.
    for s in (base, current, replayed):
        toks = s.split()
        if any(t == "=" or (t.endswith("=") and len(t) <= 3 and t != "==") for t in toks):
            return None
        if any("=" in t and not t.startswith("http") and len([c for c in t if c == "="]) == 1
               and t not in ("==", "===") and not t.startswith("#")
               for t in toks):
            # A token with a single embedded ``=`` that isn't a heading/URL/==.
            # e.g. ``key=value`` is ambiguous; decline conservatively.
            return None
    cur_toks = current.split()
    rep_toks = replayed.split()
    base_toks = base.split()
    if not cur_toks or len(cur_toks) != len(rep_toks) or len(cur_toks) != len(base_toks):
        return None
    if cur_toks == base_toks or rep_toks == base_toks:
        return None  # one-sided — other rules handle this
    if cur_toks == rep_toks:
        return None  # identical_sides handles this
    # RR13-04: the sides' changed positions must OVERLAP — fully
    # disjoint positions are a TWO-value conflict (each side owns a
    # different change) and the span overwrite would clobber the
    # loser's edit. Overlapping-but-not-identical sets stay (a side
    # may change version+date where the other changed only the date —
    # the span winner is the rule's documented semantics). Through the
    # public ladder disjoint shapes are caught by
    # disjoint_edits/token_disjoint first; this hardens against ladder
    # reordering.
    _cur_dp = {i for i in range(len(base_toks))
               if cur_toks[i] != base_toks[i]}
    _rep_dp = {i for i in range(len(base_toks))
               if rep_toks[i] != base_toks[i]}
    if not (_cur_dp & _rep_dp):
        return None
    # RR13-04: a value bump keeps the STRUCTURE — per-line token
    # counts must match across all three sides (a reorganization or
    # line-shape change declines; the reconstruct below re-wraps on
    # the base's line boundaries, so the counts are load-bearing).
    def _line_tok_counts(t: str) -> list[int]:
        return [len(ln.split()) for ln in t.split("\n")]
    _btc = _line_tok_counts(base)
    if (_btc != _line_tok_counts(current)
            or _btc != _line_tok_counts(replayed)):
        return None
    first_diff = -1
    last_diff = -1
    for i, (a, b) in enumerate(zip(cur_toks, rep_toks)):
        if a != b:
            if first_diff < 0:
                first_diff = i
            last_diff = i
    cur_span = " ".join(cur_toks[first_diff : last_diff + 1])
    rep_span = " ".join(rep_toks[first_diff : last_diff + 1])
    # Version-vs-prose guard: a CHANGELOG heading reorganization has a version-
    # like token on one side ("0.12.6") and a prose token on the other
    # ("Unreleased"). The correct merge keeps BOTH headings (a section
    # reorganization), not a value pick. Without this guard the rule takes the
    # lexicographically-later token — "Unreleased" (uppercase U > "0") —
    # silently dropping the version section. A genuine version bump has
    # version-like tokens on BOTH sides (1.47.2 vs 1.43.4); a reorganization has
    # a version on one side and prose on the other. Decline the mixed case.
    if _is_version_like(cur_span) != _is_version_like(rep_span):
        return None  # one side is a version, the other is prose — reorg, not a bump
    # RR4-20: version-bearing spans compare their EXTRACTED version
    # semantically — raw span ordering reverts the bump at the
    # two-digit crossing ("[1.9.0] …" > "[1.10.0] …" lexically, the
    # older version winning; the guard above already ensured both
    # spans are version-like or both are prose). The raw span rides
    # as the tie-break: equal versions (only the date moved) keep
    # today's later-span pick, and pure prose (no dotted number)
    # reduces to exactly today's lexicographic choice.
    winner_toks = (rep_toks
                   if _span_order_key(rep_span) > _span_order_key(cur_span)
                   else cur_toks)
    merged_toks = list(cur_toks)
    merged_toks[first_diff : last_diff + 1] = winner_toks[first_diff : last_diff + 1]
    # RR13-04: re-wrap on the BASE's line boundaries — the merge
    # substitutes token VALUES onto the shared structural scaffold;
    # the old bare " ".join FLATTENED multi-line blocks (a formatted
    # 3-line YAML value shipped as one line).
    # RR57-35: IN-PLACE span substitution — unchanged lines ship
    # VERBATIM (their \r, tabs, alignment runs, and terminators
    # preserved; the old re-wrap rebuilt EVERY line from split()
    # tokens: CRLF flipped and every intra-line whitespace run
    # collapsed on unchanged lines too, whole-hunk byte rewrites from
    # a one-token prose merge). The changed span splices the winner's
    # tokens at the original token positions; only the changed run's
    # internal spacing is the tokens' join.
    out_lines = []
    _pos = 0
    for _ln, _cnt in zip(base.split("\n"), _btc):
        _lo, _hi = _pos, _pos + _cnt
        if _cnt == 0 or _hi <= first_diff or _lo > last_diff:
            out_lines.append(_ln)  # unchanged — byte-verbatim
        else:
            _d_lo = max(_lo, first_diff)
            _d_hi = min(_hi - 1, last_diff)
            _toks = list(re.finditer(r"\S+", _ln))
            _i0, _i1 = _d_lo - _lo, _d_hi - _lo
            if 0 <= _i0 <= _i1 < len(_toks):
                _c0 = _toks[_i0].start()
                _c1 = _toks[_i1].end()
                _sub = " ".join(winner_toks[_d_lo:_d_hi + 1])
                out_lines.append(_ln[:_c0] + _sub + _ln[_c1:])
            else:  # position math failed — the honest old rebuild
                _lead = _ln[:len(_ln) - len(_ln.lstrip())]
                out_lines.append(
                    _lead + " ".join(merged_toks[_lo:_hi]))
        _pos = _hi
    return "\n".join(out_lines)


def _semver_key(version: str) -> tuple:
    """Sort key for a version string, comparing numeric components numerically.

    Parses dotted numeric components (``1.47.2`` → ``(1, 47, 2)``) so that
    ``1.10.0`` sorts AFTER ``1.9.0`` (raw lexicographic would order them wrong).
    A fully-numeric version returns ``(1, nums, suffix_key)`` where ``nums`` is
    the tuple of numeric components and ``suffix_key`` orders pre-release
    suffixes before the suffix-less version (semver precedence), and build
    metadata (``+...``) is IGNORED entirely (semver §10: equal precedence —
    ``1.0.0+build.1`` == ``1.0.0``). A non-numeric version falls back to
    ``(0, version, "")`` so it still sorts deterministically (the caller takes
    the larger key).
    """
    # RR20-33: a single leading v/V before a digit (go.mod and git
    # tags: v1.10.0) is the SAME version — strip it for the numeric
    # parse (anchored to a digit so non-version strings keep their
    # identity in the string fallback). The old parser refused the
    # prefix outright and 'v1.9.0' >= 'v1.10.0' lexicographically —
    # the resolver DOWNGRADED dependencies.
    vm = re.match(r"^[vV](?=[\d])", version)
    work = version[1:] if vm else version
    # RR22-12 followup: BUILD METADATA is not precedence. Semver §10:
    # build metadata MUST be ignored when determining version
    # precedence — 1.0.0+build.1 == 1.0.0+build.2 == 1.0.0. The old
    # key not only ordered on it, it ordered BACKWARDS: the +suffix
    # fell into the pre-release comparison, so 1.0.0+meta sorted
    # BELOW the plain 1.0.0 (a build-tagged release treated as a
    # pre-release of itself). Strip it before the suffix split;
    # only -prerelease participates. Ties keep their callers'
    # deterministic picks (the dependency rule's current-side, the
    # span rule's later-span tie-break).
    work = work.split("+", 1)[0]
    # Split off any pre-release suffix after the numeric core.
    core = work
    suffix = ""
    m = re.match(r"^[\d.]+", work)
    if m:
        core = m.group(0)
        suffix = work[len(core):]
    parts = core.split(".")
    try:
        nums = tuple(int(p) for p in parts if p != "")
    except ValueError:
        # Non-numeric component — fall back to plain string ordering.
        return (0, version, "")
    # A version WITH a pre-release suffix sorts BEFORE the same version without
    # one (semver rule); represent "no suffix" as a high-sentinel so it wins.
    # RR22-12: pre-release identifiers compare PER DOT with numeric ones
    # NUMERICALLY (1.0.0-alpha.10 > 1.0.0-alpha.2 — raw lexicographic
    # said 10 < 2) and numeric identifiers below alphanumeric ones (the
    # semver precedence rule: -1 < -alpha).
    def _pre_key(s: str) -> tuple:
        return tuple(
            (0, int(p), "") if p.isdigit() else (1, 0, p)
            for p in s.lstrip("-+").split("."))
    suffix_key = (1, "") if suffix == "" else (0, _pre_key(suffix))
    return (1, nums, suffix_key)


def _span_order_key(span: str) -> tuple:
    """RR4-20: the winner-order key for a text-value differing span.

    The first dotted number in the span (``[1.10.0] - 2024-02-01`` →
    ``1.10.0``) is extracted and keyed through :func:`_semver_key` —
    numeric components compare numerically, so the two-digit crossing
    orders correctly. The raw span rides as the tie-break: equal
    versions keep the lexicographically-later span, and a span with no
    dotted number reduces to exactly the raw comparison (the prose
    pick the rule always documented).
    """
    m = re.search(r"\d+(?:\.\d+)+", span)
    version_key = _semver_key(m.group(0)) if m else (0, "", ())
    return (version_key, span)


def _try_dependency_version_resolution(unit: ConflictUnit) -> str | None:
    """Resolve a dependency version-bump conflict by taking the semver-greater
    version (the 'newer release' heuristic).

    This is the TOML/Cargo counterpart to ``_try_text_value_resolution``. The
    prose rule declines on the brace-bearing TOML inline-table shape
    (``name = { version = "X", features = [...] }``) because its brace/``=``
    gates exclude anything that looks like code — correctly, for real code, but
    too conservative for a dependency version literal in a markdown code fence
    or Cargo.toml. This rule recognizes that specific shape.

    Fires when ALL hold:
    - The conflict's language is NOT a code language (the prose rule's gate).
      Markdown/text/yaml/toml/None qualify. At runtime a fenced-TOML block in a
      README has ``language='markdown'``; a Cargo.toml conflict has ``'toml'``.
    - Each side (base/current/replayed) is ≤ :data:`_TEXT_VALUE_MAX_LINES` lines.
    - Each side is a dependency declaration in ONE of these shapes:
        * ``name = "X.Y.Z"``              (simple version string), or
        * ``name = { ..., version = "X.Y.Z", ... }``  (TOML inline table).
    - The current and replayed sides are IDENTICAL except for the version
      literal (tokenized comparison: same token count, exactly one differing
      token span, and that span is a quoted version string). The base may differ
      more (it's the older state both sides bumped from) but must itself carry a
      version literal in the same position.

    When all conditions hold, the merge takes the side whose version literal is
    semver-greater (falling back to lexicographic for non-semver strings) and
    returns it verbatim. Declines (returns None) otherwise. The rule is
    general — any dependency version literal, not a corpus-specific patch.
    """
    # Language gate: identical to the prose rule. A real-code assignment
    # (``x = "1.2"`` in a .py file) must NOT fire here.
    lang = (unit.language or "").strip().lower()
    if lang in _CODE_LANGUAGES_FOR_TEXT_RULE:
        return None
    # Prefer the diff3-refined sides (tightest view) when present: the worktree
    # marker block may include adjacent non-conflicting lines git's 3-way merge
    # stripped, and the version bump lives in the refined (smaller) region.
    refined = unit.refined_sides
    if refined is not None:
        current, base, replayed = refined  # (current, base, replayed)
    else:
        base = unit.base.text or ""
        current = unit.current.text or ""
        replayed = unit.replayed.text or ""
    # Size gate: a value bump, not a structural rewrite.
    for s in (base, current, replayed):
        if s.count("\n") + 1 > _TEXT_VALUE_MAX_LINES:
            return None
    if not current.strip() or not replayed.strip():
        return None
    # RR51-13 (RF-948): language-threaded — a Python scope-only
    # difference between the sides is NOT identity (the one-arg full
    # collapse read it as such)
    if _normalize(current, lang) == _normalize(replayed, lang):
        return None  # identical_sides handles this

    # Recognize the dependency-version shape and extract the version literal
    # from each side. Two accepted shapes:
    #   name = "X.Y.Z"
    #   name = { ..., version = "X.Y.Z", ... }
    # RR20-34: quote-AGNOSTIC literals — TOML/YAML standardize single
    # quotes too (serde = { version = '1.0.195' }); the old double-
    # quote-only regexes declined the whole resolution and a trivial
    # version bump escalated to the LLM.
    _VERSION_IN_TABLE = re.compile(r"version\s*=\s*(['\"])([^'\"]*)\1")
    _SIMPLE_VERSION = re.compile(r"=\s*(['\"])([^'\"]*)\1")

    def _extract_version(text: str) -> "tuple[str, str] | None":
        # (version, quote) — Prefer the TOML inline-table
        # `version = "..."` form; fall back to the simple
        # `name = "..."` form only when there's no `{` (an inline
        # table would also match the simple regex on its closing —
        # avoid that).
        if "{" in text:
            m = _VERSION_IN_TABLE.search(text)
            return (m.group(2), m.group(1)) if m else None
        m = _SIMPLE_VERSION.search(text)
        return (m.group(2), m.group(1)) if m else None

    cur_x = _extract_version(current)
    rep_x = _extract_version(replayed)
    base_x = _extract_version(base)
    if not cur_x or not rep_x or not base_x:
        return None  # not a recognizable version-literal shape on all three
    cur_v, cur_q = cur_x
    rep_v, rep_q = rep_x
    base_v, _base_q = base_x
    # RR20-34's guard: quote-agnostic extraction admits ANY quoted
    # literal — the rule fires only on version-SHAPED values (a
    # numeric semver core on all three sides). Without the gate a
    # `color = 'red'/'blue'/'green'` conflict "resolved" by string
    # order (the pre-existing double-quote shape had the same hole);
    # a genuine value conflict stays unresolved.
    if not all(_semver_key(v)[0] == 1
               for v in (cur_v, rep_v, base_v)):
        return None

    # The sides must be IDENTICAL except for the version literal. Normalize by
    # replacing each side's version with a placeholder, then compare tokens.
    def _mask(text: str, v: str, q: str) -> str:
        return text.replace(f"{q}{v}{q}", f"{q}__VER__{q}", 1)
    cur_masked = _mask(current, cur_v, cur_q)
    rep_masked = _mask(replayed, rep_v, rep_q)
    # RR22-12: quote-agnostic comparison — TOML admits ' and " and a
    # bump across branches may switch spellings; the masks must differ
    # only in the version, never in quote style.
    if cur_masked.replace("'", '"') != rep_masked.replace("'", '"'):
        return None  # the sides differ in MORE than just the version

    # Resolve: take the semver-greater version. _semver_key handles numeric
    # ordering (1.10.0 > 1.9.0); non-semver falls back to string ordering.
    winner = current if _semver_key(cur_v) >= _semver_key(rep_v) else replayed
    return winner


def _try_list_union(base: str, current: str, replayed: str) -> str | None:
    """Merge two sides that each APPEND distinct items to a ``[...]`` list.

    Fires when each side is ``base`` with extra items appended inside the SAME
    list literal, the appended item-sets are disjoint, and neither side removed
    or reordered base items. The merge is base-items + current-appends +
    replayed-appends (current first — a deterministic, documented choice).

    Declines (→ None) when: there's no single list literal; a side changed the
    list's non-item structure (e.g. the assignment target, or removed an item);
    the two sides appended the SAME item; or either side touched base items.
    Handles a list that spans multiple lines (indentation preserved) or one line.
    """
    b = _find_single_list(base)
    if b is None:
        return None
    base_inner = b[0]
    # Decline multi-line lists — the rebuild flattens to one line, destroying
    # formatting. (_try_dict_union already has this guard.)
    if "\n" in base_inner:
        return None
    base_items = _split_list_items(base_inner)
    cur = _find_single_list(current)
    rep = _find_single_list(replayed)
    if cur is None or rep is None:
        return None
    # RR20-35: a SIDE's multiline expansion declines too — the base
    # guard alone let a single-line base with a multiline side flatten
    # the side's formatting back to one line (E501, destroyed layout).
    if "\n" in cur[0] or "\n" in rep[0]:
        return None
    # Each side must preserve base items verbatim (same order, no removal) and
    # differ only by appending. Compute the appended tail.
    cur_items = _split_list_items(cur[0])
    rep_items = _split_list_items(rep[0])
    cur_appended = _appended_tail(base_items, cur_items)
    rep_appended = _appended_tail(base_items, rep_items)
    if cur_appended is None or rep_appended is None:
        return None  # a side reordered/removed/edited base items
    # Disjoint appends (no shared new item). A shared item means both sides made
    # the same addition — let identical_sides/zealous handle it, not us.
    if set(cur_appended) & set(rep_appended):
        return None
    merged_items = base_items + cur_appended + rep_appended
    # Verify the surrounding text (prefix before ``[`` and suffix after ``]``)
    # is invariant across all three sides. If a side changed the assignment
    # target, a comment, or other non-item structure, the merge would silently
    # drop that side's intent by inheriting the other side's surrounding text.
    b_pre, b_suf = base[: b[1]], base[b[2]:]
    if current[:cur[1]] != b_pre or current[cur[2]:] != b_suf:
        return None
    if replayed[:rep[1]] != b_pre or replayed[rep[2]:] != b_suf:
        return None
    return (
        b_pre
        + "["
        + ", ".join(merged_items)
        + "]"
        + b_suf
    )


def _try_dict_union(base: str, current: str, replayed: str) -> str | None:
    """Merge two sides that each ADD distinct keys to a ``{...}`` dict.

    Fires when each side is ``base`` with extra key entries inside the SAME dict
    literal, the added key-sets are disjoint, and neither side changed a value
    of a shared base key. The merge is base-keys + current-keys + replayed-keys.

    Declines when: there's no single dict literal; the dict spans multiple lines
    (reconstructing multi-line indentation is fiddly and error-prone — leave
    those to the LLM); a side removed/reordered base keys; both sides added the
    SAME key; or a side changed the value of a key the other side also touched.
    Handles inline (single-line) dicts.
    """
    b = _find_single_dict(base)
    if b is None:
        return None
    base_inner = b[0]
    # Only inline (single-line) dicts: multi-line reconstruction would mangle
    # indentation. The base dict literal must not contain a newline.
    if "\n" in base_inner:
        return None
    base_entries = _split_dict_entries(base_inner)
    if base_entries is None:
        # the interior is not a `key: value` dict (a colon-less or
        # non-string comma segment) — a decline, never "nothing to
        # preserve": the sides' entries would splice over the base's
        # braces with the removed/reordered guards blind.
        return None
    cur = _find_single_dict(current)
    rep = _find_single_dict(replayed)
    if cur is None or rep is None:
        return None
    # RR20-35: symmetric — a side's multiline dict expansion declines
    # (the single-line rebuild would mangle its indentation).
    if "\n" in cur[0] or "\n" in rep[0]:
        return None
    cur_entries = _split_dict_entries(cur[0])
    rep_entries = _split_dict_entries(rep[0])
    if cur_entries is None or rep_entries is None:
        return None
    # Each side must preserve base entries (same keys, same values, same order)
    # and differ only by appending new entries.
    cur_added = _appended_tail(base_entries, cur_entries)
    rep_added = _appended_tail(base_entries, rep_entries)
    if cur_added is None or rep_added is None:
        return None
    base_keys = {e.split(":", 1)[0].strip() for e in base_entries if ":" in e}
    cur_added_keys = {e.split(":", 1)[0].strip() for e in cur_added if ":" in e}
    rep_added_keys = {e.split(":", 1)[0].strip() for e in rep_added if ":" in e}
    # No key added by both, and no added key collides with a base key.
    if cur_added_keys & rep_added_keys:
        return None
    if cur_added_keys & base_keys or rep_added_keys & base_keys:
        return None
    merged = base_entries + cur_added + rep_added
    # Verify surrounding text is invariant (same rationale as _try_list_union).
    b_pre, b_suf = base[: b[1]], base[b[2]:]
    if current[:cur[1]] != b_pre or current[cur[2]:] != b_suf:
        return None
    if replayed[:rep[1]] != b_pre or replayed[rep[2]:] != b_suf:
        return None
    # RR39-10: the rebuild rides the LOCATOR's masked offsets — the
    # invariance check above already speaks them; the rebuilder's own
    # raw re-search disagreed with its locator exactly when a string
    # literal carried a brace (the list/brace twins' law).
    return _rebuild_dict(base, merged, open_off=b[1], close_off=b[2])


def _try_brace_union(base: str, current: str, replayed: str) -> str | None:
    """Merge two sides that each APPEND distinct items to a single ``{...}`` brace
    list (C/C++ enum variants, struct field lists, initializer sets).

    The ``{...}`` analog of :func:`_try_list_union` (which matches ``[...]``) and
    the bare-comma analog of :func:`_try_dict_union` (which requires ``key:
    value`` entries). Fires for shapes like ``enum X { A, B }`` where both sides
    append a variant: list_union won't match (wrong brackets), dict_union
    declines (no ``:`` in the segments), insertion_union needs whole lines. This
    rule splits on top-level commas WITHOUT a ``:`` requirement, so enum variants
    and bare struct-field lists qualify.

    Declines (→ None) when: there's no single ``{...}``; a side changed non-item
    structure; the two sides appended the SAME item; either side touched base
    items; or the ``{...}`` spans multiple lines (the rebuild flattens to one
    line, destroying formatting — multi-line shapes defer to insertion_union,
    which is line-granular and preserves them).

    Dispatches AFTER dict_union (the more-specific keyed-entry rule) so a real
    dict ``{a: 1, b: 2}`` is handled by dict_union; brace_union only fires when
    dict_union declined (segments lack ``:``).
    """
    b = _find_single_dict(base)
    if b is None:
        return None
    base_inner = b[0]
    if "\n" in base_inner:
        return None  # multi-line → insertion_union territory
    base_items = _split_list_items(base_inner)
    cur = _find_single_dict(current)
    rep = _find_single_dict(replayed)
    if cur is None or rep is None:
        return None
    cur_items = _split_list_items(cur[0])
    rep_items = _split_list_items(rep[0])
    cur_appended = _appended_tail(base_items, cur_items)
    rep_appended = _appended_tail(base_items, rep_items)
    if cur_appended is None or rep_appended is None:
        return None  # a side reordered/removed/edited base items
    if set(cur_appended) & set(rep_appended):
        return None  # shared addition → identical_sides/zealous territory
    # RR20-35: symmetric — a side's multiline expansion declines.
    if "\n" in cur[0] or "\n" in rep[0]:
        return None
    merged_items = base_items + cur_appended + rep_appended
    # Surrounding text (prefix before ``{`` and suffix after ``}``) must be
    # invariant — a side that changed the enum/struct name or a trailing comment
    # would be silently dropped by inheriting the other side's surrounding text.
    b_pre, b_suf = base[: b[1]], base[b[2]:]
    if current[:cur[1]] != b_pre or current[cur[2]:] != b_suf:
        return None
    if replayed[:rep[1]] != b_pre or replayed[rep[2]:] != b_suf:
        return None
    return b_pre + "{" + ", ".join(merged_items) + "}" + b_suf


#: Lines that are pure structural punctuation — braces, semicolons, closing
#: brackets. They carry no semantic weight and appear in any block-structured
#: code (C/C++/Rust/Java). Ignored in the insertion_union overlap check and
#: line-explosion guard: two independent SECTION/function blocks naturally
#: share ``{``/``}`` lines, and their braces multiply when concatenated —
#: neither indicates semantic overlap or content duplication.
_STRUCTURAL_NOISE_LINES = frozenset({"{", "}", "};", "});"})


def _try_insertion_union(base: str, current: str, replayed: str) -> str | None:
    """Merge two sides that each INSERT distinct whole lines after base anchors.

    The line-granular analog of the list/dict union: both sides added whole new
    lines (no base line modified), and the added line-sets are disjoint. The
    merge interleaves both sides' insertion RUNS at their base anchors (current's
    run before replayed's run at a shared anchor). Unlike the pure-insertion
    DECLINE in disjoint/zealous/token (which treat ordering at a single shared
    anchor as ambiguous), this rule accepts distinct-line insertions.

    Declines when either side MODIFIED or DELETED a base line (only pure
    insertions qualify), or the inserted line-sets overlap.
    """
    base_lines = base.split("\n")
    cur_lines = current.split("\n")
    rep_lines = replayed.split("\n")
    cur_ins = _pure_insertion_runs(base_lines, cur_lines)
    rep_ins = _pure_insertion_runs(base_lines, rep_lines)
    if cur_ins is None or rep_ins is None:
        return None  # a side modified/deleted a base line
    # Disjoint inserted lines (a line both sides added → ambiguous, decline).
    # Blank lines AND pure structural punctuation ({, }, };) are ignored in
    # the overlap check: they carry no semantic weight and appear in any
    # block-structured code. Without this, two independent SECTION/function
    # blocks that share a standalone ``{`` brace line would falsely register
    # as overlapping content, declining a trivial additive merge and forcing
    # the LLM (which may truncate on large insertions like test data arrays).
    cur_flat = [ln for run in cur_ins.values() for ln in run
                if ln.strip() and ln.strip() not in _STRUCTURAL_NOISE_LINES]
    rep_flat = [ln for run in rep_ins.values() for ln in run
                if ln.strip() and ln.strip() not in _STRUCTURAL_NOISE_LINES]
    if set(cur_flat) & set(rep_flat):
        return None
    # Merge: walk base, emitting each base line preceded by any insertion runs
    # anchored before it (current's run first, then replayed's). Trailing runs
    # (anchored after the last base line) append at the end.
    out: list[str] = []
    for i, bl in enumerate(base_lines):
        out.extend(cur_ins.get(i, []))
        out.extend(rep_ins.get(i, []))
        out.append(bl)
    out.extend(cur_ins.get(len(base_lines), []))
    out.extend(rep_ins.get(len(base_lines), []))
    # Size sanity guard: a pure insertion union should produce exactly
    # base_lines + both sides' distinct insertions (including blank lines).
    # If the output is larger than that, the rule kept extra (deleted) content
    # alongside the new — a sign the entity-splitting made a sub-unit look like
    # pure insertion when the whole conflict had deletions. Decline so the LLM
    # handles it. (Catches the nlohmann-0020 defect where deleted code
    # was re-emitted beside the replacements — RR51-09: the
    # parenthetical never closed, its predicate lost mid-sentence.)
    # Line-explosion guard: if any normalized line appears MORE times in the
    # output than in any side (base/current/replayed), the rule duplicated
    # content beyond what either side contains. This catches cases where
    # entity-splitting made a sub-unit look like pure insertion but the parent
    # conflict had content that was duplicated by the union. (The prior size
    # guard was a tautology — len(out) always equals base + insertions by
    # construction. This per-line check catches the actual duplication pattern.)
    from collections import Counter as _Ctr
    def _nl(text):
        return _Ctr(" ".join(l.split()) for l in text.split("\n") if l.strip())
    _bc = _nl("\n".join(base_lines))
    _cc = _nl(current)
    _rc = _nl(replayed)
    _oc = _nl("\n".join(out))
    for _line, _cnt in _oc.items():
        if _line in _STRUCTURAL_NOISE_LINES:
            continue  # braces multiply when blocks concatenate — expected
        _allowed = max(_bc.get(_line, 0), _cc.get(_line, 0), _rc.get(_line, 0))
        if _cnt > _allowed:
            return None  # line duplicated beyond what any side contains
    return "\n".join(out)


def _side_add_del_counts(base_lines, side_lines):
    """(added, deleted) line counts for one side vs the base (difflib)."""
    import difflib as _dl
    added = deleted = 0
    for tag, i1, i2, j1, j2 in _dl.SequenceMatcher(
            None, base_lines, side_lines, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag != "delete":
            added += j2 - j1
        if tag != "insert":
            deleted += i2 - i1
    return added, deleted


def _try_text_additive_union(unit, current: str, replayed: str) -> str | None:
    """Non-code files whose both sides overwhelmingly ADDED content: union
    the additions.

    CHANGELOG/doc merges are additive unions — each branch prepends its own
    entries (and both re-add a shared "## [Unreleased]" heading, which is why
    insertion_union's disjointness check declines them). Measured on the
    36-case tokio CHANGELOG corpus (sprint-17 WS2b): the line-union scores
    sim 1.000 against the oracle on 34/36 and >= 0.92 on all; the 16 cases
    the sprint-16 census lost (empty LLM responses on >20KB prompts that
    cannot fit the endpoint's hard 8192-token context) all sit in this shape,
    so this rule resolves them without ever calling the model.

    Gating: the ADDITIVITY condition runs on the WHOLE-FILE sides (hunk-level
    diffs see empty refined bases and cannot distinguish adds from deletes);
    the MERGE runs on the refined hunk like every other rule. A side counts
    as overwhelmingly additive when it deleted <= 8 lines AND its additions
    outnumber deletions 8:1 (pure additions trivially qualify; real rewrites
    like tokio-0105's +726/-370 decline).
    """
    from capybase.verification import structural_gate_applies
    path = getattr(unit, "path", "") or ""
    if structural_gate_applies(path):
        return None  # code file — the code rules own it
    # The gates' suffixes are not the whole of "code". A language the value
    # rules class as code (`_CODE_LANGUAGES_FOR_TEXT_RULE`) that no
    # structural gate covers — Kotlin, C# and their like, none of them
    # supported languages — is still no place for a changelog's union: both
    # sides' additions were spliced into one buffer as if they were entries.
    if getattr(unit, "language", None) in _CODE_LANGUAGES_FOR_TEXT_RULE:
        return None
    # Whole-file sides: the orchestrator stashes the pristine merge-index
    # texts in structural_metadata (marker units carry conflict-block-only
    # current/replayed; diffing a block vs the whole-file base reads as a
    # total rewrite and declines everything). Fall back to the unit's own
    # side texts (tests, whole-file units).
    _wf = (getattr(unit, "structural_metadata", None) or {}).get(
        "whole_file_sides") or {}
    # split("\n"), not splitlines(): the retraction counters below key
    # these grids while the walk keys "\n" cells, so a base line holding
    # a form feed, a vertical tab or a stray \r must be ONE cell here or
    # its key is absent from both counts and the walk resurrects
    # current's deletion as replayed's addition. The trailing empty cell
    # is inert: the counters filter blank cells and the diff counts a
    # shared trailing cell as equal.
    wf_base = (_wf.get("base") or (unit.base.text if unit.base is not None else "") or "").split("\n")
    wf_cur = (_wf.get("current") or (unit.current.text if unit.current is not None else "") or "").split("\n")
    wf_rep = (_wf.get("replayed") or (unit.replayed.text if unit.replayed is not None else "") or "").split("\n")
    if not wf_cur or not wf_rep:
        return None
    ca, cd = _side_add_del_counts(wf_base, wf_cur)
    ra, rd = _side_add_del_counts(wf_base, wf_rep)
    if ca == 0 or ra == 0:
        return None  # one-sided change belongs to Rule 3 (one_sided_change)
    for added, deleted in ((ca, cd), (ra, rd)):
        if deleted > 8:
            return None
        if deleted and added < 8 * deleted:
            return None
    # Union at the hunk level via a monotone two-pointer walk. Shared lines
    # are anchors; at each anchor the output takes current's additions for
    # that segment first, then replayed's buffered additions, then the
    # anchor itself. This matches insertion_union's current-before-replayed
    # run convention and anchors each run where it sits: prepend (changelogs
    # — each side's entries above a shared tail) and append (a README gaining
    # a bullet at the end — the blessed corpus's text-combine shape).
    cur_lines = current.split("\n")
    rep_lines = replayed.split("\n")
    # RR39-11: a replayed line with no match ahead in current is NOT
    # automatically replayed's addition — when the line is a BASE line
    # whose occurrence count current's side REDUCED, current DELETED it
    # (the additivity gate above admits a side that deleted <= 8 lines
    # with >= 8:1 additions), and an additive union must never
    # resurrect a deliberate retraction. The walk consults the
    # whole-file base (the gate's own axis); OCCURRENCE-count-aware,
    # so a repeated anchor whose count current preserved keeps
    # RR-N-39's honest buffer (the occurrence was consumed, not
    # deleted).
    from collections import Counter as _Counter
    _base_n = _Counter(ln.strip() for ln in wf_base if ln.strip())
    _cur_n = _Counter(ln.strip() for ln in wf_cur if ln.strip())
    _rep_n = _Counter(ln.strip() for ln in wf_rep if ln.strip())
    out: list[str] = []
    rep_buffer: list[str] = []
    i = 0
    for rep_ln in rep_lines:
        key = rep_ln.strip()
        # RR-N-39: an anchor must exist AHEAD in current. The old
        # static-set test (key in cur_set, built once before the
        # loop) passed for a key whose only match was already
        # consumed — a repeated '### Added' subheading or common
        # bullet — and the advance loop then drained current to EOF
        # (every remaining line emitted as an "addition"), silently
        # DROPPED the anchor line itself (i == len → the append
        # guard failed), and wedged the walk at EOF for the rest of
        # the file. One scan finds the next match at/after i; no
        # match buffers the line as replayed's own addition — the
        # honest reading of a repeated anchor whose occurrence is
        # already consumed.
        match = next(
            (k for k in range(i, len(cur_lines))
             if cur_lines[k].strip() == key), None) if key else None
        if match is not None:
            # RR57-55: the retraction law is SYMMETRIC — a base line
            # REPLAYED deleted is never re-injected from current's
            # in-between stream either (the old walk emitted
            # current's kept copy between anchors, resurrecting
            # replayed's deliberate retraction; the RR39-11 gate
            # below only guarded current's retractions).
            _seg = [ln for ln in cur_lines[i:match]
                    if not (ln.strip() and
                            _base_n.get(ln.strip(), 0)
                            > _rep_n.get(ln.strip(), 0))]
            out.extend(_seg)
            out.extend(rep_buffer)
            rep_buffer = []
            out.append(cur_lines[match])
            i = match + 1
        elif key and _base_n.get(key, 0) > _cur_n.get(key, 0):
            pass  # a base line current deleted — never re-anchor it
        else:
            rep_buffer.append(rep_ln)
    tail = cur_lines[i:]
    # A trailing blank is the file's newline, not current's segment addition
    # — keep it after replayed's buffered additions.
    while tail and not tail[-1].strip():
        rep_buffer.append(tail.pop())
    out.extend(tail)
    out.extend(rep_buffer)
    # Both sides' trailing newline produces two trailing blanks — keep one.
    while len(out) > 1 and not out[-1].strip() and not out[-2].strip():
        out.pop()
    merged = "\n".join(out)
    if not merged.strip():
        return None
    return merged


# C/C++ preprocessor directives eligible for directive_union. Only the ADDITIVE
# directives (#include, #define, #pragma, #undef) — NOT conditional directives
# (#ifdef/#if/#else/#endif), which form a tree structure that needs parsing.
_DIRECTIVE_RE = re.compile(
    r"^\s*#\s*(include|define|pragma|undef)\b"
)


def _is_directive_line(line: str) -> bool:
    return bool(_DIRECTIVE_RE.match(line))


def _try_directive_union(unit) -> str | None:
    """Merge C/C++ preprocessor directive additions that insertion_union declined.

    The one gap ``_try_insertion_union`` (which fires earlier in the dispatch)
    leaves: when both sides add the IDENTICAL directive line (e.g. both add
    ``#include <newheader.h>``), insertion_union treats the shared addition as
    ambiguous and declines (its disjoint-set check). This rule closes that gap
    with DEDUPLICATION — identical directive additions collapse to one copy.

    Strictly additive: fires only when each side is a pure insertion of
    ``#include``/``#define``/``#pragma``/``#undef`` lines against base (no base
    line modified or deleted), exactly like insertion_union's preconditions. The
    difference is only in how OVERLAPPING additions are handled: insertion_union
    declines on overlap; directive_union dedupes (a shared ``#include`` is
    unambiguous — keep one copy, not two).

    NOT in scope: ``#ifdef``/``#if``/``#else``/``#endif`` (conditional structure
    — needs tree parsing); include sorting/reordering (the feedback warns
    include order can be semantic; this rule preserves base order, current's
    distinct directives before replayed's). C/C++ only — other languages have no
    ``#`` directives.
    """
    lang = unit.language
    if not is_c_family(lang):
        return None
    # RR-F-22: prefer the diff3-refined (hunk-scoped) triple — against
    # the whole-file raw base, a marker-hunk slice reads as a mass
    # deletion and _pure_insertion_runs declines forever.
    _refined = unit.refined_sides
    if _refined is not None:
        current, base, replayed = _refined[0], _refined[1], _refined[2]
    else:
        base = unit.base.text or ""
        current = unit.current.text or ""
        replayed = unit.replayed.text or ""
    base_lines = base.split("\n")
    cur_ins = _pure_insertion_runs(base_lines, current.split("\n"))
    rep_ins = _pure_insertion_runs(base_lines, replayed.split("\n"))
    if cur_ins is None or rep_ins is None:
        return None  # a side modified/deleted a base line
    # Only fire when the added lines are ALL directives (otherwise this is a
    # mixed add that insertion_union already handled or declined for good reason).
    cur_flat = [ln for run in cur_ins.values() for ln in run]
    rep_flat = [ln for run in rep_ins.values() for ln in run]
    if not cur_flat or not rep_flat:
        return None  # nothing added on a side → not the directive-add shape
    if not all(_is_directive_line(ln) for ln in cur_flat + rep_flat):
        return None  # non-directive additions → insertion_union's territory
    # Dedupe: a directive both sides added collapses to one copy. Distinct
    # directives from each side are kept (current's before replayed's).
    cur_set = set(cur_flat)
    rep_set = set(rep_flat)
    shared = cur_set & rep_set
    if not shared:
        return None  # no overlap → insertion_union already resolved the disjoint case
    # Walk base, emitting each anchor's own directive block at the
    # position BOTH sides agreed on. RR57-36: current's run rides
    # VERBATIM — its distinct and shared lines sit exactly where
    # current put them — then replayed's run follows with its shared
    # lines suppressed (current's copy already carries them), keeping
    # insertion_union's current-before-replayed ordering.
    out: list[str] = []
    # RR29-17: the per-anchor emission is valid only when both sides
    # agreed on the anchors. With DIFFERING anchor sets it relocated a
    # side's include from its anchor (after line 10, before the
    # module's types) to the other's (line 2) — ahead of the
    # declarations it depends on, compiling on lucky orders so
    # validation never caught it. Decline the divergent shape;
    # insertion_union owns the disjoint-anchor territory.
    if set(cur_ins) != set(rep_ins):
        return None
    # RR39-23: PER-ANCHOR emission. The old single-block-at-min_anchor
    # form hoisted every shared directive to the LOWEST anchor even
    # when both sides agreed on several — the same relocation class
    # RR29-17 documented: a uses_foo.h both sides anchored AFTER the
    # #define it consumes landed BEFORE it. A single shared anchor
    # reproduces the old emission exactly.
    def _emit_anchor(idx: int) -> None:
        # RR57-36: current's run rides VERBATIM — the shared lines sit
        # exactly where current put them. The old three-phase emission
        # (current's distinct, then shared, then replayed's) hoisted a
        # shared directive PAST current's own additions — the
        # intra-anchor relocation RR29-17/RR39-23 fixed cross-anchor;
        # include order can be semantic (this rule's own docstring
        # says so). Replay's run follows with its shared lines
        # suppressed (current's verbatim copy already carries them).
        cur_run = cur_ins.get(idx, [])
        rep_run = rep_ins.get(idx, [])
        out.extend(cur_run)
        out.extend(ln for ln in rep_run if ln not in shared)

    for i, bl in enumerate(base_lines):
        if i in cur_ins or i in rep_ins:
            _emit_anchor(i)
        out.append(bl)
    for a in sorted(set(cur_ins) | set(rep_ins)):
        if a >= len(base_lines):
            _emit_anchor(a)  # the trailing anchor (after the last line)
    return "\n".join(out)


def _extract_definition_names(lines: list[str]) -> dict[str, str]:
    """Map function/method definition NAME → its full signature text.

    Scans for lines that look like C/C++/Rust function/method definitions or
    declarations: ``<type> <name>(...)`` followed by ``{`` or ``;`` (either on
    the same line or the next line). Returns a dict of name → the trimmed
    signature line. Used by the convergent-add guard to detect "both sides
    added a function with the same name but different signatures."
    """

    names: dict[str, str] = {}
    # Match: identifier immediately followed by ``(`` with parameters, ending
    # with ``)``, optionally followed by trailing C++ qualifiers (const,
    # noexcept, override, final, &, &&) and then ``{`` or ``;``. The ``{`` or
    # ``;`` may be on the NEXT line (common C++ brace-on-next-line style), or
    # the full body may be on one line (``void foo() { return 1; }``).
    sig_pat = re.compile(
        r"\b([A-Za-z_]\w*)\s*(?:<[^>]*>)?\s*\([^)]*\)"
        r"(?:\s*(?:const|noexcept|override|final|&|\|\||=\s*(?:default|delete)))*"
        r"\s*(?:[;{].*)?\s*$"
    )
    skip_keywords = frozenset({
        "if", "while", "for", "switch", "return", "sizeof", "catch",
        "fn", "def", "class", "struct", "enum", "namespace", "typedef",
    })
    for idx, ln in enumerate(lines):
        stripped = ln.strip()
        if not stripped or stripped.startswith(("#", "//", "/*", "*")):
            continue
        # Exclude lines that are clearly statements, not definitions.
        if stripped.startswith(("return ", "if ", "while ", "for ", "throw ",
                                "assert", "static_assert")):
            continue
        m = sig_pat.search(stripped)
        if not m:
            continue
        name = m.group(1)
        if name in skip_keywords:
            continue
        # Exclude bare function CALL statements: a definition/declaration has
        # a return type before the name. A call like ``log_error(msg);`` has
        # the callee name at the start of the line (empty prefix before it).
        # A definition like ``void foo();`` or ``std::string bar()`` has a
        # type prefix before the name.
        pre_call = stripped[:m.start()].strip()
        if not pre_call or "=" in pre_call:
            # No return type before the name, or an assignment RHS call
            # (e.g. ``auto x = make_foo(ctx);``) — not a definition.
            continue
        # Confirm this is a definition/declaration: the line ends with ``;``,
        # ``{`` (brace on same line), or ``}`` (one-line body like
        # ``void foo() { return 1; }``); OR the next non-blank line starts
        # with ``{`` (brace on next line).
        next_stripped = ""
        if idx + 1 < len(lines):
            next_stripped = lines[idx + 1].strip()
        is_def = (
            stripped.endswith((";", "{", "}"))
            or next_stripped.startswith(("{",))
        )
        if is_def:
            names[name] = stripped
    return names


def _additions_have_same_name_conflict(
    cur_flat: list[str], rep_flat: list[str],
    language: str | None = None,
) -> bool:
    """True when both sides' additions define a function with the same name but
    different signature text — a signature conflict, not an additive merge.

    RR40-16: matching signatures are not matching DEFINITIONS — both
    sides adding ``def helper():`` with divergent bodies passed the
    signature compare (and Python's ``def`` never reached it: the
    C-shaped extractor needs ``{``/``;``), and the merge emitted the
    shared header with BOTH bodies under it. Each shared function's
    whole body is compared too — per line whitespace-normalized but
    otherwise literal, so two sides whose same function differs only in
    a comment or docstring line DECLINE (the report's plain-strip
    design; the LLM owns the merge — the safe direction)."""
    cur_defs = _extract_definition_names(cur_flat)
    rep_defs = _extract_definition_names(rep_flat)
    shared_names = set(cur_defs) & set(rep_defs)
    for name in shared_names:
        if cur_defs[name] != rep_defs[name]:
            return True  # same function name, different signatures
    cur_bodies = _function_bodies(cur_flat, language)
    rep_bodies = _function_bodies(rep_flat, language)
    for name in set(cur_bodies) & set(rep_bodies):
        if cur_bodies[name] != rep_bodies[name]:
            return True  # same function, divergent implementations
    return False


# RR40-16: keyword-introduced FUNCTION heads (containers — class,
# struct, impl — are deliberately absent: two sides adding members
# to one container is the union this merge exists for).
_FUNCTION_HEAD_RE = re.compile(
    r"^\s*(?:(?:pub(?:\s*\([^)]*\))?|async|export|static|inline|unsafe"
    r"|const|extern(?:\s+\"[^\"]*\")?)\s+)*"
    r"(?:def|fn|func|function)\s+([A-Za-z_]\w*)")


# RR40-16 (review): the heads that open a CONTAINER — a method is
# keyed by its container so same-named methods of DIFFERENT classes
# (two sides each adding a class with its own __init__/new) are never
# compared as one function.
_CONTAINER_HEAD_RE = re.compile(
    r"^\s*(?:(?:pub(?:\s*\([^)]*\))?|export|default|abstract|final"
    r"|public|private|protected|static|unsafe|sealed|partial)\s+)*"
    r"(?:class|struct|impl|trait|interface|namespace|mod|enum|union)\b")


def _container_of(flat: list[str], i: int) -> str:
    """The stripped head of the container enclosing ``flat[i]`` by
    indentation ('' at top level or under a non-container line)."""
    ind = len(flat[i]) - len(flat[i].lstrip())
    if ind == 0:
        return ""
    for j in range(i - 1, -1, -1):
        ln = flat[j]
        if len(ln) - len(ln.lstrip()) < ind:
            return ln.strip() if _CONTAINER_HEAD_RE.match(ln) else ""
    return ""


def _function_bodies(flat: list[str],
                     language: str | None = None) -> dict[str, str]:
    """(container, name) key -> the function's whole definition,
    whitespace-normalized per line (indentation-insensitive). Keyword
    heads (def/fn/func/function) plus the C-shaped signatures
    ``_extract_definition_names`` finds. A brace-bodied head (ending
    ``{``, or Allman ``{`` next) runs to its matching close over braces
    MASKED in the unit's own language (a ``"}"`` literal must not end
    the body; a Python ``# don't`` comment must not open a C char
    literal and blank every later brace — the review pass's "c"-only
    mask did); any other head (Python, a one-line C body) runs over the
    more-indented lines after it. Bare ``;`` declarations carry no
    implementation and are skipped. The key carries the enclosing
    container's head and, for a repeated (container, name) — a nested
    def sharing a top-level def's name — its occurrence index, so no
    body is dropped from the comparison.

    Residuals (decline-safe, the LLM owns them): a method whose
    container line is NOT among the additions (a member added into an
    existing class, a C++ out-of-class ``Alpha::reset()``, a Go receiver
    method) keys by its bare name, so two sides adding same-named
    members to DIFFERENT existing types still decline; an
    unterminated literal (a prose apostrophe, a C++14 digit separator
    the lexer misreads — ``1'ab'``) over-runs the extent to the end, a
    false decline."""
    from capybase.verification import _mask_strings_and_comments
    # EVERY language masks — in its own lexer rules (None: C, the seat's
    # default). The bias is the point: an extent error that OVER-runs
    # (an unterminated literal blanks the rest — a prose apostrophe,
    # `It's simple:`, does this under every lexer mode) makes bodies
    # differ and DECLINES, the safe direction; raw brace counting
    # TRUNCATES at a quoted `}` on both sides and hides the divergence
    # behind it — a silent wrong merge (probed on shell). The third
    # review pass's raw mode for prose/data languages traded the first
    # for the second; reverted.
    masked = _mask_strings_and_comments(
        "\n".join(flat), language or "c").split("\n")
    c_heads = {sig: name
               for name, sig in _extract_definition_names(flat).items()}
    out: dict[str, str] = {}
    for i, ln in enumerate(flat):
        m = _FUNCTION_HEAD_RE.match(ln)
        name = m.group(1) if m else c_heads.get(ln.strip())
        if not name:
            continue
        base_key = f"{_container_of(flat, i)}\x00{name}"
        key = base_key
        n_seen = 1
        while key in out:
            n_seen += 1
            key = f"{base_key}\x00{n_seen}"
        stripped = ln.strip()
        if stripped.endswith(";") and "{" not in stripped:
            continue  # a bare declaration carries no implementation
        body = [stripped]
        nxt = flat[i + 1].strip() if i + 1 < len(flat) else ""
        mhead = masked[i].rstrip()
        if mhead.endswith("{") or nxt.startswith("{"):
            depth = mhead.count("{") - mhead.count("}")
            opened = "{" in mhead
            for j in range(i + 1, len(flat)):
                if opened and depth <= 0:
                    break
                body.append(flat[j].strip())
                depth += masked[j].count("{") - masked[j].count("}")
                opened = opened or "{" in masked[j]
        elif not stripped.endswith(";"):
            indent = len(ln) - len(ln.lstrip())
            for ln2 in flat[i + 1:]:
                if len(ln2) - len(ln2.lstrip()) <= indent:
                    break
                body.append(ln2.strip())
        out[key] = "\n".join(body)
    return out


def _try_convergent_addition_merge(base: str, current: str, replayed: str,
                                   language: str | None = None) -> str | None:
    """Merge when both sides added the same (or nearly the same) content.

    When both sides independently added identical lines relative to base, the
    correct merge is to keep one copy and append any unique extras from each
    side. This is the ``both_add`` shape where the additions overlap (shared
    lines) but aren't fully disjoint.

    Returns None when the sides aren't pure additions (either side modified or
    deleted base lines), or when the additions don't share enough content to be
    considered convergent (≥50% of the smaller side's additions are shared).
    """
    base_lines = base.split("\n")
    cur_lines = current.split("\n")
    rep_lines = replayed.split("\n")
    cur_ins = _pure_insertion_runs(base_lines, cur_lines)
    rep_ins = _pure_insertion_runs(base_lines, rep_lines)
    if cur_ins is None or rep_ins is None:
        return None  # a side modified/deleted base lines
    cur_flat = [ln for run in cur_ins.values() for ln in run if ln.strip()]
    rep_flat = [ln for run in rep_ins.values() for ln in run if ln.strip()]
    if not cur_flat or not rep_flat:
        return None
    cur_set = set(cur_flat)
    rep_set = set(rep_flat)
    shared = cur_set & rep_set
    smaller = min(len(cur_set), len(rep_set))
    if smaller == 0 or len(shared) < smaller * 0.5:
        return None  # not convergent enough
    # Same-name definition guard: if both sides' additions each introduce a
    # function/method with the SAME name but DIFFERENT text, this is a
    # signature conflict (both sides wrote alternative versions of the same
    # function), not an additive merge. Concatenating both would produce two
    # real definitions → duplicate_definition failure. Decline so the LLM
    # picks one. (The shared doc-comment lines create enough overlap for the
    # convergence threshold to pass, but the function bodies diverge.)
    if _additions_have_same_name_conflict(cur_flat, rep_flat, language):
        return None
    # Build the merge: walk base, at each anchor emit current's additions
    # first, then replayed's additions not already covered. RR-N-40 — THE
    # COVERAGE LAW: coverage is a Counter of CURRENT's copies PRE-COMPUTED
    # over ALL of current's additions (interior and trailing anchors alike)
    # BEFORE the walk — a streaming count is forward-only and would let
    # replayed's copy of a shared line emit when current's copy sits at a
    # LATER anchor, duplicating content the old global dedup kept single
    # (up to whole duplicated blocks). Current's runs emit VERBATIM (a
    # line repeating within one side's own additions — multiple break; in
    # a switch — is a legitimate repetition, never collapsed), and a
    # replayed line is suppressed only when a covered copy REMAINS
    # (decrementing — the copy is consumed); replayed's own emissions never
    # increase coverage, so the union is the multiset union — max(cur
    # copies, rep copies) per line, in either anchor order. THE TEAR GUARD:
    # when current's run at an anchor ends with a standalone block closer
    # and replayed's first EMITTED line there is an indented interior
    # fragment, appending it after the closed block is uncompilable —
    # decline (the LLM owns the shape).
    from collections import Counter as _Counter
    _CLOSERS = frozenset({"}", "};", ")", "});", "]", "];"})

    def _rep_emissions(run: list[str], coverage: "_Counter") -> list[str]:
        """Replayed's lines minus the covered shared copies."""
        emitted: list[str] = []
        for ln in run:
            if ln.strip() and ln in shared and coverage[ln] > 0:
                coverage[ln] -= 1
                continue
            emitted.append(ln)
        return emitted

    def _torn(cur_run: list[str], rep_out: list[str]) -> bool:
        cur_nb = [ln for ln in cur_run if ln.strip()]
        rep_nb = [ln for ln in rep_out if ln.strip()]
        return bool(
            cur_nb and rep_nb
            and cur_nb[-1].strip() in _CLOSERS
            and rep_nb[0][:1] in (" ", "\t"))

    coverage: _Counter = _Counter(
        ln for run in cur_ins.values() for ln in run if ln.strip())
    out: list[str] = []
    for i, bl in enumerate(base_lines):
        if i in cur_ins:
            for ln in cur_ins[i]:
                out.append(ln)
        if i in rep_ins:
            rep_out = _rep_emissions(rep_ins[i], coverage)
            if _torn(cur_ins.get(i, []), rep_out):
                return None
            out.extend(rep_out)
        out.append(bl)
    # Trailing insertions — the same law.
    out.extend(cur_ins.get(len(base_lines), []))
    rep_out = _rep_emissions(
        rep_ins.get(len(base_lines), []), coverage)
    if _torn(cur_ins.get(len(base_lines), []), rep_out):
        return None
    out.extend(rep_out)
    return "\n".join(out)


# Helpers for the union rules (pure, regex-based — no AST needed).


def _find_single_list(text: str):
    """The ``(inner, open_offset, close_offset)`` of the SOLE ``[...]`` list in
    text, or None.

    ``inner`` is the text between the brackets; ``open_offset``/``close_offset``
    are the char offsets of the ``[`` and ``]`` (so the caller can splice).
    Rejects nested/extra brackets (a single list with no inner ``[``).

    Also rejects SUBSCRIPT / index expressions: a ``[`` immediately preceded by
    an identifier char, ``]``, or ``)`` is an indexing operation (``a[0]``,
    ``call()[1]``, ``grid[r][c]``), NOT a list literal. Without this guard, two
    sides editing a subscript (``a[0]`` → ``a[0, 1]`` / ``a[0, 2]``) would be
    wrongly merged into ``a[0, 1, 2]`` (turning an integer subscript into a
    tuple subscript) — a wrong merge that's valid Python and can slip through.
    A list literal's ``[`` follows ``=`` / whitespace / ``(`` / ``,`` / start.
    """

    # RR29-04: the SOLE bracket is located on the MASKED copy — the
    # old RAW search found the bracket inside a string literal
    # (PATTERN = "[a]" on both sides with edits INSIDE the string
    # unioned into PATTERN = "[a, b, c]": a wrong deterministic merge
    # that still parses, shipped with no model call). The mask is
    # length-preserving, so the offsets transfer verbatim.
    from capybase.adapters.string_lexer import blank_strings_and_comments
    masked = blank_strings_and_comments(text, None)
    m = re.search(r"\[(.*)\]", masked, re.DOTALL)
    if m is None:
        return None
    inner = text[m.start() + 1:m.end() - 1]
    m_inner = masked[m.start() + 1:m.end() - 1]
    if "[" in m_inner or "]" in m_inner:
        return None
    open_off = m.start()  # offset of '['
    close_off = m.end()   # offset just after ']'
    # Reject subscript: the char right before '[' is an identifier char / ']'
    # / ')' → it's an indexing operation, not a list literal.
    if open_off > 0:
        prev = text[open_off - 1]
        if prev.isalnum() or prev == "_" or prev in "])":
            return None
    return (inner, open_off, close_off)


def _split_list_items(inner: str) -> list[str]:
    """Split a list literal's interior into stripped items (no surrounding []).

    String-aware AND escape-aware: a ``,`` inside a string literal (``"a,b"``)
    is NOT a separator, and an escaped quote (``\\"``) does NOT close the string.
    Without escape-awareness, ``"c\\"d"`` closes the string at the escaped quote,
    corrupting the split and causing a false decline of a valid list-union merge.
    """
    if not inner.strip():
        return []
    items: list[str] = []
    cur = ""
    in_str: str | None = None
    chars = list(inner)
    i = 0
    n = len(chars)
    while i < n:
        ch = chars[i]
        if in_str is not None:
            cur += ch
            if ch == "\\" and i + 1 < n:
                # Escape: skip the next char (it can't close the string).
                cur += chars[i + 1]
                i += 2
                continue
            if ch == in_str:
                in_str = None
            i += 1
            continue
        if ch in ('"', "'"):
            in_str = ch
            cur += ch
            i += 1
            continue
        if ch == ",":
            if cur.strip():
                items.append(cur.strip())
            cur = ""
            i += 1
            continue
        cur += ch
        i += 1
    if cur.strip():
        items.append(cur.strip())
    return items


def _find_single_dict(text: str):
    """The ``(inner, open_off, close_off)`` of the SOLE ``{...}`` dict in text.

    Returns None if there's not exactly one brace-delimited dict. ``inner`` is
    the text between the braces. ``open_off`` / ``close_off`` are the byte
    offsets of the ``{`` and just after the ``}``.
    """

    # RR29-04: masked location, the list twin's law — a brace pair
    # inside a string literal is content, never a dict.
    from capybase.adapters.string_lexer import blank_strings_and_comments
    masked = blank_strings_and_comments(text, None)
    m = re.search(r"\{(.*)\}", masked, re.DOTALL)
    if m is None:
        return None
    inner = text[m.start() + 1:m.end() - 1]
    m_inner = masked[m.start() + 1:m.end() - 1]
    if "{" in m_inner or "}" in m_inner:
        return None
    return (inner, m.start(), m.end())


def _split_dict_entries(inner: str) -> list[str] | None:
    """Split a dict interior into entries (``key: value``), preserving text.

    STRING-AWARE and escape-aware (delegates to :func:`_split_list_items`, the
    same string/escape-aware top-level-comma splitter the list rule uses): a
    comma INSIDE a string value (``"hello, world"``, ``"a:b,c"``) must NOT split
    the entry. The naive ``inner.split(",")`` tore such values apart; the
    post-hoc ``all(':')`` guard happened to decline the corrupted halves (so no
    wrong merge ever resulted) but it caused dict_union to wrongly DECLINE a
    legitimate both-sides-add-keys merge whenever a value contained a comma.

    Remains conservative: a comma in a NON-string context whose segment lacks a
    ``:`` (e.g. a function-call value ``f(a, b)``) is a decline — ``None``, NOT
    the empty-dict ``[]`` the blank interior answers. The two answers must stay
    distinct: a decline read as "no base entries" makes every side entry an
    addition and the rebuild splices the sides' entries over the base's braces.
    """
    if not inner.strip():
        return []
    # Reuse the string/escape-aware top-level-comma splitter. A comma inside a
    # string literal is no longer a separator; a top-level comma still is.
    parts = _split_list_items(inner)
    # Conservative: keep only when every segment looks like `key: val`. A
    # top-level comma whose segment lacks ':' (e.g. ``f(a, b)``) → decline
    # (None — see the docstring: distinct from the empty-dict []).
    if not all(":" in p for p in parts):
        return None
    return parts


def _appended_tail(base_items: list, side_items: list):
    """The items ``side`` appended after ``base``, or None if it didn't.

    Returns the suffix of ``side_items`` following a verbatim copy of
    ``base_items`` as a prefix (base preserved in order, unchanged). None means
    the side reordered, removed, or edited base items — not a pure append.
    """
    n = len(base_items)
    if len(side_items) < n:
        return None
    if side_items[:n] != base_items:
        return None
    tail = side_items[n:]
    return tail if tail else None  # no append → not our shape (let other rules)


def _rebuild_dict(
    base: str, entries: list[str], *,
    open_off: int | None = None, close_off: int | None = None,
) -> str | None:
    """Rebuild ``base``'s dict literal with the given ``entries`` (comma-joined).

    RR39-10: the span comes from the CALLER's masked locator
    (``_find_single_dict`` — RR29-04's law: a brace pair inside a
    string literal is content, never a dict). The old raw greedy
    DOTALL re-search here relocated the rebuild span into a string: a
    ``{`` in a preceding literal swallowed the dict line and the
    merged entries spliced INSIDE the string — a merge that
    ``exec``\\ s cleanly and ships with no model call."""
    if open_off is None or close_off is None:
        # RR39-10's review note: the offsets are the CONTRACT (the
        # masked locator's spans). The old raw greedy DOTALL re-search
        # here was the disease one naive future call away — relocated
        # the rebuild span into a string literal and spliced entries
        # INSIDE it, an exec-clean merge with no model call. Decline
        # instead of guessing; the single production caller always
        # passes the offsets.
        return None
    inner = ", ".join(entries)
    return base[:open_off] + "{" + inner + "}" + base[close_off:]


def _pure_insertion_runs(
    base_lines: list[str], side_lines: list[str]
) -> dict[int, list[str]] | None:
    """Map each base-line index to the RUN of lines ``side`` inserted before it.

    Returns None if ``side`` is not a pure insertion (it modified or deleted a
    base line). Uses histogram diff to align ``side_lines`` against ``base_lines``:
    every base line must appear unchanged and in order; the only allowed
    difference is ``insert`` opcodes, each recorded as a run keyed by the base
    index it precedes. A run anchored at ``len(base_lines)`` is a trailing
    insertion (after the last base line). This run-based model (vs. per-line
    keys) correctly handles multi-line insertion blocks.
    """
    sm = line_matcher(base_lines, side_lines)
    runs: dict[int, list[str]] = {}
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag != "insert":
            # replace/delete → the side touched a base line, not a pure insert.
            return None
        # An insert at base range [i1, i2) (i1 == i2 for a pure insert) precedes
        # base line i1; the inserted side-lines [j1, j2) are the run.
        runs.setdefault(i1, []).extend(side_lines[j1:j2])
    return runs


def _try_fragment_superset_merge(
    base: str, current: str, replayed: str, *, declines: list | None = None,
) -> str | None:
    """TRIAL-R80 (serde-0040's unit 9): the signature-fragment union.

    One side is PURE INSERTIONS over base (a verbatim superset — it
    only added lines); the other MODIFIED base with its line count
    preserved. The two edits are independent by construction, so the
    union is mechanical: splice the inserter's runs into the
    modifier's text at their base-relative positions. THE LIVE SHAPE
    the cascade missed: a 2-line signature fragment (A added the
    ``container_attrs`` param; B changed ``) -> P<Expr> {`` to
    ``) -> Result<P<Expr>, ()> {``) routed ``rewrite_vs_edit`` by the
    shape router's imbalance heuristic — which correctly skips
    token_disjoint (the token splice crosses rewrite boundaries;
    clickhouse-0024) but took the WHOLE-LINE union with it. This rule
    is safe exactly where that skip is warranted: it never splices
    tokens across the modifier's boundary, it inserts whole lines at
    base anchors into a line-count-preserving modification. Declines
    (journaled, the census channel) when the modifier changed the
    line count — positional anchors need the correspondence.
    """
    base_lines = base.split("\n")
    if not base_lines or base_lines == [""]:
        return None
    for ins_side, mod_side in ((current, replayed), (replayed, current)):
        if ins_side == mod_side:
            continue
        runs = _pure_insertion_runs(base_lines, ins_side.split("\n"))
        if runs is None or not runs:
            # not a strict pure-insert superset over a non-empty base
            continue
        mod_lines = mod_side.split("\n")
        if len(mod_lines) != len(base_lines):
            if declines is not None:
                declines.append((
                    "fragment_superset_declined",
                    {"reason": "modifier_changed_line_count",
                     "base_lines": len(base_lines),
                     "modifier_lines": len(mod_lines)}))
            continue
        if mod_side == base:
            continue  # one-sided (an earlier rule owns that shape)
        out: list[str] = []
        for i in range(len(base_lines) + 1):
            out.extend(runs.get(i, []))
            if i < len(mod_lines):
                out.append(mod_lines[i])
        merged = "\n".join(out)
        if merged not in (mod_side, ins_side):
            return merged
        return None
    return None


def _try_zealous_merge(base: str, current: str, replayed: str) -> str | None:
    """Per-base-line 3-way merge.

    Aligns each side against base line-by-line via histogram diff. For every base
    region, resolves it as:

    - **agreed** — both sides made the same replacement → emit it.
    - **one-sided** — exactly one side diverged from base there → take it.
    - **conflict** — both diverged differently → give up (return None).

    Returns None the moment any region is a genuine two-sided disagreement, OR
    if either side contains a *pure insertion* (a change with no base anchor),
    because the ordering of two independent insertions is ambiguous and merging
    them could drop or reorder a side's intent. That conservatism is what keeps
    the rule safe by construction — it only ever emits merges where, for every
    base line touched, at most one side actually changed the content.
    """
    base_lines = _split_cells_pop_terminator(base)
    cur_regions, cur_has_insert = _change_regions(
        base_lines, _split_cells_pop_terminator(current))
    rep_regions, rep_has_insert = _change_regions(
        base_lines, _split_cells_pop_terminator(replayed))
    if cur_has_insert or rep_has_insert:
        return None  # pure insertion: ordering ambiguous → defer to LLM
    if not cur_regions or not rep_regions:
        # No replace/delete regions against base (only possible insertions,
        # already excluded above) → nothing for zealous to merge here.
        return None
    # R31-OBS-1: REGION-ABUTMENT modify/delete — git's own conflict
    # class. A pure-deletion region of one side TOUCHING a changed
    # region of the other conflicts under git's alignment on every
    # probed shape (same-length, shrunk, grown, interior-delete,
    # delete-before-replace — merge-file rc=1 on all; only SEPARATED
    # edits merge clean). The count-differential guard below skips
    # the same-count class, and the histogram's block alignment can
    # separate what git overlaps — the walk then dropped the deleted
    # tail lines the other side kept as context, silently deciding a
    # git-flagged conflict. Deletion-vs-deletion abutment stays
    # mergeable (agreed or adjacent deletions are not this class).
    for _ds, _de in [(st, e) for st, (e, r) in cur_regions.items()
                     if not r]:
        for _os, (_oe, _orp) in rep_regions.items():
            if _orp and (_de == _os or _ds == _oe):
                return None
    for _ds, _de in [(st, e) for st, (e, r) in rep_regions.items()
                     if not r]:
        for _os, (_oe, _orp) in cur_regions.items():
            if _orp and (_de == _os or _ds == _oe):
                return None
    # Modify/delete adjacency guard (mirrors the disjoint rule's guard). A
    # deletion by one side of a base line ADJACENT to a line the other side
    # changed is a genuine conflict (git flags it — the diffs overlap when
    # aligned), but the line-by-line walk would apply the deletion as a one-
    # sided change and silently drop the line the other side's edit abuts.
    # Decline so the conflict escalates. Only applied when current and replayed
    # have DIFFERENT line counts (an asymmetric add/remove — a real deletion):
    # when they have the SAME (shorter-than-base) count, the "deletions" are
    # typically shared context outside a conflict marker block (base is the
    # whole file, current/replayed are the block), not a real modify/delete.
    cur_split = _split_cells_pop_terminator(current)
    rep_split = _split_cells_pop_terminator(replayed)
    if (
        len(cur_split) != len(rep_split)
        and _has_delete_adjacent_to_other_change(base_lines, cur_split, rep_split)
    ):
        return None

    out: list[str] = []
    i = 0
    n = len(base_lines)
    while i < n:
        in_cur = i in cur_regions
        in_rep = i in rep_regions
        if in_cur and in_rep:
            cur_end, cur_rep = cur_regions[i]
            rep_end, rep_rep = rep_regions[i]
            # Overlapping regions must cover the exact same base span; a partial
            # overlap is ambiguous (where does one edit's region end?) so bail.
            if cur_end != rep_end:
                return None
            base_seg = base_lines[i:cur_end]
            if cur_rep == rep_rep:
                out.extend(cur_rep)            # agreed: both made the same change
            elif cur_rep == base_seg:
                out.extend(rep_rep)            # current conceded → take replayed
            elif rep_rep == base_seg:
                out.extend(cur_rep)            # replayed conceded → take current
            else:
                return None                    # genuine two-sided conflict
            i = cur_end
        elif in_cur:
            end, rep = cur_regions[i]
            # Span-overlap guard: if a replayed region starts WITHIN (i, end)
            # (this cur region spans past it), the jump to `end` would skip it.
            # That's only safe if the skipped region's replacement is already
            # covered by `rep` at the CORRECT positional offset. Otherwise the
            # replayed edit is silently dropped — decline.
            for rs in range(i + 1, end):
                if rs in rep_regions:
                    re_, rrep = rep_regions[rs]
                    if not _region_covered(
                            rep, i, end, rs, re_, rrep, base_lines):
                        return None
            out.extend(rep)
            i = end
        elif in_rep:
            end, rep = rep_regions[i]
            # Symmetric guard: a current region starting within (i, end).
            for cs in range(i + 1, end):
                if cs in cur_regions:
                    ce, crep = cur_regions[cs]
                    if not _region_covered(
                            rep, i, end, cs, ce, crep, base_lines):
                        return None
            out.extend(rep)
            i = end
        else:
            out.append(base_lines[i])
            i += 1
    return _restore_trailing_newline("\n".join(out), base, current, replayed)


def _region_covered(
    emitted: list[str], span_start: int, span_end: int, r_start: int, r_end: int,
    r_replacement: list[str], base_lines: list[str],
) -> bool:
    """True if the other side's region replacement is already covered by ``emitted``.

    When one side's region (spanning base lines ``[span_start, span_end)``)
    spans past the other's region (``[r_start, r_end)``), the walk emits the
    spanning side and jumps past the other. This is only safe if the jumped-past
    region's edit is redundant — its replacement already appears at the CORRECT
    POSITIONAL offset within ``emitted`` (not just as a coincidental suffix). If
    the jumped-past edit differs or is a pure deletion, it would be silently
    dropped.

    ``span_start`` is the spanning region's base-line start; ``r_start`` is the
    jumped-past region's base-line start. The positional offset is
    ``r_start - span_start``. The replacement must align exactly there.

    LENGTH INVARIANT: the 1:1 base-line→emitted-line correspondence only holds
    when the spanning side's replacement is the SAME length as its base span
    (``len(emitted) == span_end - span_start``). A grown or shrunk replacement
    shifts every position after the change, so the naive offset is an arbitrary
    position and a coincidental textual match could wrongly declare the inner
    edit "covered" — silently dropping the other side's change. When the lengths
    differ, decline (return False) so the conflict escalates.

    Exception: a pure DELETION (``r_replacement == []``) is covered when the
    deletion is fully contained within the spanning side's span AND the spanning
    side genuinely deleted those lines — either length-preserving with nothing
    emitted at the offset, or (RR31-02) SHRUNK with the emitted block EQUAL to
    the unchanged base prefix ``base_lines[span_start:r_start]`` (the shrinkage
    is then exactly the tail's deletion). Length-only evidence cannot say that —
    interior shrinkage shifts surviving tail lines past the offset too — so
    unverified shrinkage declines and the conflict escalates. The
    span-containment check (``r_end <= span_end``) is essential: without it, a
    deletion that extends PAST the spanning side's span would be declared
    "covered" and the base lines beyond the span (which the spanning side
    deliberately kept) would be silently dropped from the merge.
    """
    if not r_replacement:
        # A pure deletion is covered if (a) the deletion region is fully
        # contained within the spanning side's span — otherwise base lines past
        # the span get dropped — AND (b) the spanning side ALSO deleted that base
        # line (emitted no content at the deletion's positional offset).
        if r_end > span_end:
            return False
        offset = r_start - span_start
        if len(emitted) == (span_end - span_start):
            return offset >= len(emitted)
        # RR29-74: under shrinkage the positional offset is arbitrary
        # — an INTERIOR deletion's "covered" verdict rested only on
        # SOME content shrinking, not on THIS line's deletion (the
        # docstring's own condition (b), unmet). Tail deletions
        # (r_end == span_end) stay covered only when CONTENT-VERIFIED
        # (RR31-02): the emitted block must EQUAL the unchanged base
        # prefix base_lines[span_start:r_start] — the shrinkage is
        # then exactly the tail's deletion. Length-only evidence
        # passed interior shrinkage too (surviving tail lines shifted
        # past the offset) and the replayed deletion silently dropped
        # from the merge; the equality subsumes the offset test.
        if r_end != span_end:
            return False
        return emitted == base_lines[span_start:r_start]
    if len(emitted) != (span_end - span_start):
        return False
    offset = r_start - span_start
    if offset < 0 or offset + len(r_replacement) > len(emitted):
        return False
    return emitted[offset : offset + len(r_replacement)] == r_replacement


def _change_regions(
    base: list[str], other: list[str]
) -> tuple[dict[int, tuple[int, list[str]]], bool]:
    """Map base-start index → (base_end_excl, replacement_lines) for each
    replace/delete region ``other`` makes against base.

    Returns ``(regions, has_pure_insertion)``. A pure insertion (a change with
    ``i1 == i2``, i.e. no base anchor) sets ``has_pure_insertion=True`` so the
    caller can refuse to merge — two independent insertions have ambiguous
    ordering. This mirrors ``_regions_against_base`` but signals inserts instead
    of silently dropping them.
    """
    regions: dict[int, tuple[int, list[str]]] = {}
    has_insert = False
    matcher = line_matcher(base, other)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i1 == i2:
            has_insert = True
            continue
        regions[i1] = (i2, other[j1:j2])
    return regions, has_insert


def _merge_disjoint_regions(
    base: list[str], cur: list[str], rep: list[str],
    cur_changed: set[int], rep_changed: set[int],
) -> str:
    """Reconstruct a merged text by applying each side's non-overlapping edits.

    Walks ``base`` line by line. For each base line:
    - if it's the start of current's changed region → emit current's replacement
      block and skip past the region;
    - elif it's the start of replayed's changed region → emit replayed's block;
    - else emit the base line unchanged.
    Because the changed-region sets are disjoint, the two substitutions never
    collide. Pure insertions (no base anchor) are handled by the caller
    (``_try_disjoint_merge`` declines them via ``_has_pure_insertion`` before
    calling this), so this function always returns a complete merged text.
    """
    # Build per-side opcode maps: base_start -> (base_end_exclusive, replacement_lines).
    cur_regions = _regions_against_base(base, cur)
    rep_regions = _regions_against_base(base, rep)

    out: list[str] = []
    i = 0
    n = len(base)
    while i < n:
        if i in cur_regions and i not in rep_changed:
            end_excl, repl = cur_regions[i]
            out.extend(repl)
            i = end_excl
            continue
        if i in rep_regions and i not in cur_changed:
            end_excl, repl = rep_regions[i]
            out.extend(repl)
            i = end_excl
            continue
        # Unchanged by either side → keep base line.
        out.append(base[i])
        i += 1
    return "\n".join(out)


def _has_pure_insertion(base: list[str], other: list[str]) -> bool:
    """True if ``other`` has a pure insertion (new lines with no base anchor).

    Used by _try_disjoint_merge to decline when a side's insertion would be
    silently dropped by _merge_disjoint_regions (which only handles
    replace/delete regions anchored on base lines).
    """
    matcher = line_matcher(base, other)
    for tag, i1, i2, _j1, _j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i1 == i2:
            return True  # pure insertion: no base anchor
    return False


def _regions_against_base(base: list[str], other: list[str]) -> dict[int, tuple[int, list[str]]]:
    """Map each changed base-line-index to (exclusive_end, replacement_lines_from_other).

    Only covers replace/delete regions anchored on at least one base line. Pure
    insertions (i1==i2) are omitted — their base anchor is ambiguous for merging.
    """
    regions: dict[int, tuple[int, list[str]]] = {}
    matcher = line_matcher(base, other)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if i1 == i2:
            continue  # pure insertion: no base anchor, ambiguous for disjoint merge
        replacement = other[j1:j2]
        # Anchor the region at its first base line; mark the whole base range so
        # the merge walk can skip it. We only need the entry point in the dict
        # (the walk consumes end_excl), but record the full range for overlap tests.
        regions[i1] = (i2, replacement)
    return regions


# ---------------------------------------------------------------------------
# Entity-level disjoint resolution (Weave/Aura)
# ---------------------------------------------------------------------------

#: Function-declaration keywords that, when leading a header line, identify the
#: enclosing node as a bare FUNCTION (not a class/impl container). Used by
#: ``_rebuild_container`` to decide whether to emit merged entities flat (bare-
#: function conflict — the entities ARE the output) or splice them inside the
#: container's header+trailer. Covers both supported families (Python/Rust) plus
#: the other Family-A languages the parser recognizes, with the leading
#: visibility/async modifiers that may precede the keyword.
_FN_DECL_KEYWORDS = (
    "def", "fn", "func", "fun", "function",
)
_VISIBILITY_PREFIXES = (
    "pub", "export", "public", "private", "protected",
    "internal", "extern", "unsafe", "async",
)
_FIELD_DECL_KEYWORDS = frozenset({"const", "static", "let", "type", "var"})


def _first_real_keyword(header_line: str) -> str:
    r"""Strip leading visibility prefixes (including ``pub(crate)``/``pub(super)``
    /``pub(in path)``) and return the first real declaration keyword, or ``""``.

    Handles stacked modifiers: ``pub unsafe static``, ``pub(crate) async fn``,
    ``unsafe pub(in crate::m) extern fn``, etc. Also handles ``extern "C"``
    (the ABI string after ``extern`` is consumed as part of the modifier).
    """
    toks = header_line.lstrip().split()
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in _VISIBILITY_PREFIXES:
            i += 1
            # After ``extern``, skip an optional ABI string (``"C"``, ``"system"``).
            if t == "extern" and i < len(toks) and toks[i].startswith('"'):
                i += 1
            continue
        if t.startswith("pub(") and not t.endswith(")"):
            # ``pub(in crate::m)`` split into multiple tokens — consume until ``)``.
            i += 1
            while i < len(toks) and not toks[i].endswith(")"):
                i += 1
            if i < len(toks):
                i += 1  # consume the ``)`` token
            continue
        if t.startswith("pub("):
            # Single-token ``pub(crate)`` — consumed.
            i += 1
            continue
        break
    return toks[i] if i < len(toks) else ""


def _is_bare_function_header(header_line: str) -> bool:
    """True when ``header_line`` declares a bare function (not a container).

    Handles visibility/async modifiers preceding the function keyword:
    ``pub fn``, ``pub(crate) fn``, ``export function``, ``async def``,
    ``unsafe extern fn``, etc. A class/struct/impl/enum header returns False.
    """
    return _first_real_keyword(header_line) in _FN_DECL_KEYWORDS


def _has_name_collision(merged_ids: list) -> bool:
    """True when two merged entities share the same resulting ``(kind, name)``.

    The merge-walk's ``seen`` set is keyed by canonical BASE identity, so a
    rename (cur: foo->bar, recorded under canonical foo) and an independent
    addition (rep: fresh bar, canonical bar) both emit a ``bar`` — a malformed
    container with a doubled method. Callers use this to DECLINE (return None)
    so the conflict escalates to the line/LLM path rather than producing a
    silently-wrong doubled entity.

    Overloads are already declined upstream by ``has_duplicate_identities``
    (same identity in one version), so any collision here is always a
    malformation, never a legitimate merge.
    """
    emitted: set = set()
    for e in merged_ids:
        key = (e.kind, e.name)
        if key in emitted:
            return True
        emitted.add(key)
    return False


def _body_content(body: str, lang: str | None = None) -> str:
    """The body with its signature/header line removed, normalized.

    Thin delegate to the canonical :func:`abstract_parser.entity_body_content`
    (consolidation #2). Both strip the header line and normalize the rest via
    the parser's comment/string-aware :func:`normalize_body`, so the
    resolver's rename signal AGREES with the parser's ``unit_body_fingerprint``
    by construction — no longer by manually-maintained coincidence.

    ``lang`` selects the comment marker (``//`` for Family-A, ``#`` for
    Python/Ruby) so the fingerprint and this signal stay consistent per language.
    """
    from capybase.adapters.abstract_parser import entity_body_content
    return entity_body_content(body, lang=lang)


def _body_below_header(body: str, lang: str | None = None) -> str:
    """Strip the declaration header and whitespace-collapse the body content.

    Used by ``_is_pure_rename`` to compare a renamed entity's body against the
    base WITHOUT the header (a rename changes the header by definition) while
    preserving string values (so a string-value edit registers as a divergence).
    Handles one-liners (``def f(): x``) — a naive ``split("\\n", 1)`` strips their
    entire content. Uses a STRING-PRESERVING header split (not the parser's
    ``split_header_body``, which blanks string values via ``normalize_body``).
    """
    rest = _strip_decl_header(body, lang)
    return _ws_collapse(rest, lang=lang)


def _strip_decl_header(body: str, lang: str | None = None) -> str:
    """Strip the declaration header line from ``body``, preserving strings.

    For multi-line bodies, drops the first line. For one-liners, splits at the
    header boundary: Python ``def f(): BODY`` → ``BODY`` (after the first ``:)``);
    Family-A ``fn f() { BODY }`` → the content after the first line or within the
    braces. Does NOT blank string values (unlike ``split_header_body``).

    The header boundary is found on a STRING-BLANKED copy so a ``:`` or ``{``
    inside a string literal in the header (e.g. a default arg ``x="a:b"``) is
    not mistaken for the boundary. The slice is then applied to the ORIGINAL
    body so string values in the body portion are preserved.
    """
    if "\n" in body:
        # RR36-10: through the DECLARATION line (decorators/attributes above
        # it stay as content — the canonical raw split, string-preserving)
        from capybase.adapters.abstract_parser import _raw_header_body_split
        return _raw_header_body_split(body, lang=lang)[1]
    # Find the header boundary on a string-blanked copy (so ':'/'{' inside a
    # string in the header doesn't trigger a false split). Uses the canonical
    # lexer so EVERY string form is handled (Rust raw, C++ raw, triple-quote);
    # a naive regex-only blanker would leak raw-string content and let a ':'
    # or '{' inside a raw string false-trigger the header split.
    from capybase.adapters.string_lexer import blank_strings
    blanked = blank_strings(body, lang, string_char=" ")
    if lang in (None, "python", "ruby"):
        # Python one-liner: ``def f(): return 1`` → header is ``def f():``
        idx = blanked.find(":")
        if 0 <= idx < len(body) - 1:
            return body[idx + 1:].strip()
    else:
        # Brace-lang one-liner: ``fn f() { x }`` → body is ``x``
        idx = blanked.find("{")
        if 0 <= idx < len(body) - 1:
            return body[idx + 1:].strip()
    return body


def _ws_collapse(body: str, lang: str | None = None) -> str:
    """Whitespace-collapse a body, stripping comment-only lines (string-preserving).

    Used for the agreed-rename body-divergence check: a string-VALUE edit
    (``return "v2"`` vs ``return "v3"``) must register as a divergence so a
    same-name-two-sided rename with different values is flagged a conflict,
    not silently resolved by dropping one side. But a COMMENT-only difference
    must NOT register — the rest of the system (3-way diff, detect_renames_2way,
    match_entities) treats a comment-only diff as a non-divergence (an agreed
    rename), and the resolver must agree. The comment/string-stripping
    :func:`_body_content` would blank string values away (too aggressive);
    a naive whitespace collapse would flag comment diffs (too sensitive).

    Delegates to the 3-way diff's :func:`_normalize_body_ws_only` (the single
    lang-aware, string-preserving, comment-stripping normalizer) so all paths
    agree on what counts as a body divergence.
    """
    from capybase.adapters.structural_diff import _normalize_body_ws_only
    return _normalize_body_ws_only(body, lang=lang)


def _detect_renames(
    side_ents: list, base_ents: list, lang: str | None = None,
) -> tuple[dict, dict]:
    """Detect renames of base entities on one side (rename handler, §2.2).

    Thin delegate to the canonical :func:`abstract_parser.detect_renames_2way`
    (consolidation #2). The 2-way rename algorithm — index base by body-content,
    find side entities whose old name is gone but whose body matches, apply the
    substantial-body guard — now lives in ONE place
    (``abstract_parser``), shared by this resolver, ``match_entities``, and
    ``semantic_diff``. Returns ``(renames, base_ids_removed)`` unchanged.

    ``lang`` is forwarded so the body-content match strips the RIGHT comment
    marker per language — otherwise a Rust rename that also edits a ``//``
    comment won't pair, disagreeing with the lang-aware parse-time fingerprint.
    """
    from capybase.adapters.abstract_parser import detect_renames_2way
    return detect_renames_2way(base_ents, side_ents, lang=lang)


@dataclass
class _EntityMergeCtx:
    """Shared context for the entity-level merge strategies.

    Both :func:`_try_entity_disjoint` and :func:`_try_refactoring_aware_merge`
    need the same setup: enumerate entities in the enclosing container on all
    three sides, detect renames, and build the base identity index. This
    dataclass carries that context so the two strategies share ONE preamble
    (extracted below) instead of ~40 lines of near-verbatim scaffolding each.
    """

    enc_text: str
    lang: str
    base_text: str
    cur_text: str
    rep_text: str
    base_ents: list
    cur_ents: list
    rep_ents: list
    base_by_id: dict
    cur_renames: dict
    cur_removed: set
    rep_renames: dict
    rep_removed: set
    emit_header: bool
    emit_trailer: bool
    # RR55-20: the guard-forced seats carry the leading non-entity
    # lines (a comment/blank run tree-sitter excludes from every
    # entity body — flat emission alone would silently drop the
    # comment, the :5645 preservation rationale) and the flat-emission
    # law (RR55-23: body_indent reads enc line 1, which on a
    # multi-line statement block is the statement's own continuation
    # indent — prepending it to every merged entity's first line
    # corrupts the splice).
    lead_lines: tuple = ()
    flat_bodies: bool = False
    # RR57-34: the file's own line convention (file_eol over the raw
    # side texts) — the reassembly joins content lines with it, so a
    # CRLF corpus keeps CRLF and an LF corpus is byte-identical.
    eol: str = "\n"


def _first_entity_lead_end(enc_lines: list, lang: "str | None") -> int:
    """RR55-20: the index where the leading non-entity run ends — the
    run of blank/comment lines tree-sitter excludes from every entity
    body (the run the flat rebuild preserves as ``lead_lines``). Zero
    when the text opens on real content."""
    prefixes = _comment_line_prefixes(lang)
    for i, ln in enumerate(enc_lines):
        if (not ln.strip() or ln.lstrip().startswith(prefixes)
                # RR57-04: a stripped BARE ``*`` line — the javadoc
                # separator. It can never join the prefix tuple
                # (RR53-02's law: ``*p;`` is code-initial), but in a
                # LEAD run it is the comment's own separator — the
                # sibling-seat law RF-949 applied 80 lines away
                # (RR55-06) and missed here: the separator ended the
                # lead at index 2 and the flat rebuild DROPPED the
                # comment tail.
                or ln.strip() == "*"):
            continue
        return i
    return len(enc_lines)


_C_TYPE_PREFIXES = (
    "int ", "char ", "float ", "double ", "bool ", "void ", "long ",
    "short ", "unsigned ", "signed ", "static ", "const ", "auto ",
    "let ", "var ", "final ", "struct ", "class ", "enum ", "union ",
    "typedef ", "template ", "impl ", "fn ", "pub ", "trait ",
    "interface ", "virtual ", "inline ", "extern ",
)
_C_CONTROL_STARTS = (
    "if", "for", "while", "switch", "else", "do", "case", "catch",
    "return", "throw", "goto", "continue", "break", "delete",
)
_PY_DECL_RE = re.compile(
    r"^\s*(?:@[\w.]+(?:\([^)]*\))?\s*\n\s*)*"
    r"(?:async\s+)?(?:def\s+\w+|class\s+\w+)")


def _declaration_shaped(entity, lang: str) -> bool:
    """RR57-24: whether an enumerated entity is a DECLARATION (the
    grain entity merging exists for) rather than a statement the
    carver minted into a pseudo-entity — an assignment-with-call
    ``x = open();`` (function 'open'), a torn control-flow fragment
    (``i < m;`` as a field). Reads the entity's first body line;
    python wants a ``def``/``class`` (decorators allowed), C-family
    wants a type-prefixed declaration or a call-headed signature —
    never an assignment or control-flow statement."""
    body = (getattr(entity, "body", "") or "").strip()
    if not body:
        return False
    first = body.split("\n", 1)[0].strip()
    if lang == "python":
        return bool(_PY_DECL_RE.match(first))
    if any(first.startswith(k) for k in _C_CONTROL_STARTS):
        return False
    head = first.split("(", 1)[0]
    if "=" in head and not any(first.startswith(t)
                               for t in _C_TYPE_PREFIXES):
        return False  # an assignment (`x = open`, `sum += arr`) — not a decl
    return ("(" in first
            or any(first.startswith(t) for t in _C_TYPE_PREFIXES))


def _statement_block_sides(base_ents, cur_ents, rep_ents,
                           lang: str) -> bool:
    """RR57-24: True when NO entity across the three sides is
    declaration-shaped — the sides are a statement block, and entity
    merging statements certifies reorders and body-drops."""
    ents = list(base_ents or []) + list(cur_ents or []) + \
        list(rep_ents or [])
    if not ents:
        return True
    return not any(_declaration_shaped(e, lang) for e in ents)


#: Languages the entity merge family accepts (the structural parser's
#: grammar set). Named once: the rename engagement probe reports
#: ``language_supported`` from the same constant — the probe diagnoses
#: this gate, so both seats must spell the same membership.
_ENTITY_MERGE_LANGUAGES = ("python", "rust", "c", "cpp", "c++")


def _entity_merge_side_texts(
        unit: ConflictUnit) -> tuple[str, str, str, str]:
    """The side texts the entity family's walks run on, prepared: the
    diff3-refined (hunk-scoped) triple when refinement recorded one,
    each normalized through the one-line law, plus the file's own EOL
    convention for the reassembly join. One preparation, two readers —
    the family's preamble and the rename engagement probe, whose job
    is to diagnose this gate on the inputs it actually sees.

    RR-F-22: the entity enumeration runs on the HUNK-SCOPED triple
    when diff3 refinement recorded one — the raw base is the WHOLE
    stage-1 file for marker units, and a whole-file base_ents set
    floods the merge walks (every unchanged FILE entity emitted into
    a resolution spliced at the unit's hunk marker_span — the
    multi-class file duplication) and permanently disables the
    inner-container re-anchor below (its <=1-entity precondition
    can never hold against a many-entity file).

    RR57-34: ONE LINE LAW across enumeration, identity comparison,
    and reassembly. The parser's entity spans on CRLF text attach
    the next line's ``\\r\\n`` to each later entity's body
    (``'\\r\\nint b;'``), so a CRLF side's entities compare
    different from their LF twins, identities duplicate, and the
    reassembly emits stray ``\\r`` cells with double terminators.
    Normalize every text the entity path touches to content lines
    (union_text.file_lines — endings stripped, phantom popped) and
    carry the file's own convention (file_eol) for the reassembly
    join: content bytes preserved exactly, the convention preserved
    end to end, LF inputs byte-identical to the raw path (their
    cells never carried ``\\r``).
    """
    from capybase.union_text import file_eol, file_lines, join_lines
    _refined = unit.refined_sides
    if _refined is not None:
        base_text = _refined[1] or ""
        cur_text = _refined[0] or ""
        rep_text = _refined[2] or ""
    else:
        base_text = unit.base.text or ""
        cur_text = unit.current.text or ""
        rep_text = unit.replayed.text or ""
    eol = file_eol(base_text, cur_text, rep_text)

    def _one_law(t: str) -> str:
        return join_lines(file_lines(t), "\n") if t else t

    return (_one_law(base_text), _one_law(cur_text), _one_law(rep_text),
            eol)


def _prepare_entity_merge(unit: ConflictUnit) -> _EntityMergeCtx | None:
    """The shared preamble for entity-level merge strategies.

    Both :func:`_try_entity_disjoint` and :func:`_try_refactoring_aware_merge`
    do the same setup — the only code that previously differed between their
    ~40-line preambles was whitespace and comment wording. This consolidates it:

      1. Guard: structural parser available, the language is one of
         ``_ENTITY_MERGE_LANGUAGES``, and a container comes from the
         metadata's ``enclosing_node_text`` or, when the metadata has
         none, from current's own text.
      2. Enumerate entities (base/current/replayed), descending into the
         container body when the top-level enumeration returned only the
         container itself.
      3. Decline on duplicate identities.
      4. Build the base identity index and detect per-side renames.

    Returns the shared context, or ``None`` when any precondition fails (the
    caller treats ``None`` as "decline — escalate to the next strategy").
    """
    try:
        from capybase.adapters import structural
    except Exception:  # noqa: BLE001
        return None
    lang = unit.language
    if lang not in _ENTITY_MERGE_LANGUAGES:
        return None
    meta = unit.structural_metadata
    enc_text = meta.get("enclosing_node_text")
    if not enc_text:
        # S28-135 (scoped gate relaxation): metadata-free path — the CURRENT
        # side's own text provides the container framing (it is the region's
        # target-state evolution, and the entity enumeration below is the
        # real gate: sides that fail to parse into entities decline). The
        # metadata, when present, remains authoritative.
        enc_text = unit.current.text or ""

    # The hunk-scoped triple (RR-F-22) and the one-line law (RR57-34)
    # live in the shared preparation below — also the engagement
    # probe's inputs, so the probe diagnoses what the family sees.
    (_base_text, _cur_text, _rep_text,
     _eol) = _entity_merge_side_texts(unit)
    # RR57-34: the enclosure rides the same one-line law (its lines
    # compare against the normalized sides').
    from capybase.union_text import file_lines, join_lines
    enc_text = join_lines(file_lines(enc_text), "\n") if enc_text \
        else enc_text

    # RR-N-22: THE FRAMING EMISSION LAW. The merged entity bodies
    # return inside the container's framing (header + close) only
    # when that framing sits in the REPLACED region — the lines the
    # rule's text will overwrite: the hunk's three texts, BOTH SIDES AND
    # THEIR BASE (the refined hunk's when diff3 refinement recorded one,
    # else the raw side texts and the raw base). The base counts because
    # the rule overwrites the hunk as a whole — a framing line held by
    # the base alone is replaced as much as one a side holds. When the
    # framing sits in the KEPT region — the refined_placement flanks
    # the composition re-attaches around the rule text, or the file
    # above/below an inner marker span — re-emitting it duplicates
    # the container (a nested class redefinition in python, a
    # doubled close brace in rust). The compare is EXACT per line
    # (same-file provenance makes indentation reliable, and it is
    # the discriminator that matters: a nested fn's indented
    # ``    }`` is NOT the impl's column-0 close — a stripped
    # compare would false-positive the trailer back into the rust
    # duplication). A line is in exactly one region, so membership
    # is unambiguous.
    _replaced_lines = set(
        (_cur_text + "\n" + _rep_text + "\n" + _base_text)
        .split("\n"))
    _enc_lines = enc_text.split("\n") if enc_text else []
    _header_line = _enc_lines[0] if _enc_lines else ""
    _close_line = ""
    if lang != "python":
        for _ln in reversed(_enc_lines):
            if _ln.strip():
                if _ln in ("}", "};"):
                    _close_line = _ln
                break
    emit_header = bool(_header_line.strip()) and _header_line in \
        _replaced_lines
    emit_trailer = bool(_close_line) and _close_line in \
        _replaced_lines
    flat_bodies = False
    lead_lines: tuple = ()

    base_ents = structural.enumerate_entities(_base_text, lang)
    cur_ents = structural.enumerate_entities(_cur_text, lang)
    rep_ents = structural.enumerate_entities(_rep_text, lang)
    if base_ents is None or cur_ents is None or rep_ents is None:
        return None  # parse failed on at least one side

    # The enclosing node is a CONTAINER (class/impl/module). The conflict sides
    # are the whole container's evolution, so a module-level enumeration returns
    # the container itself (one "class Store" entity) — not the methods inside
    # it. To get the inner entities (the actual unit of entity merge), re-enumerate
    # anchored INSIDE the container body.
    if len(base_ents) <= 1 and len(cur_ents) <= 1 and len(rep_ents) <= 1:
        # R29-F2 (RR29-52): anchor PER-TEXT — the old single span
        # came from enc_text's coordinate space (the worktree
        # container or the raw current side) while these
        # enumerations run over the REFINED trio (post-RR-F-22
        # narrower hunk slices that do not share row 0 with the
        # container): units_in_container returned the children of
        # whatever unit encloses that row in EACH fragment's own IR
        # — a different container, or a tree-sitter recovery
        # synthetic (the `or ents` fallback only caught EMPTY
        # results, never wrong ones). Each side now anchors inside
        # ITS OWN container copy — the second-non-blank-line law,
        # applied in each text's own coordinates.
        _b_span = _inner_anchor(_base_text)
        _c_span = _inner_anchor(_cur_text)
        _r_span = _inner_anchor(_rep_text)
        if (_b_span is not None and _c_span is not None
                and _r_span is not None):
            base_ents = structural.enumerate_entities(
                _base_text, lang, container_span=_b_span) or base_ents
            cur_ents = structural.enumerate_entities(
                _cur_text, lang, container_span=_c_span) or cur_ents
            rep_ents = structural.enumerate_entities(
                _rep_text, lang, container_span=_r_span) or rep_ents

    # RR57-24: THE STATEMENT-BLOCK DECLINE. The carver's `;`
    # classification can mint pseudo-entities from plain statements —
    # an assignment-with-call `x = open();` reads as function 'open';
    # a torn control-flow fragment reads as a field — and the entity
    # walk then merges STATEMENTS as container children: both sides'
    # blocks appended at the end (a reorder past close()), divergent
    # header fragments spliced (a loop body dropped). Entity merging
    # exists for DECLARATION additions to a container; when no side
    # carries a single declaration-shaped entity, the sides are a
    # statement block and both entity rules decline (the LLM sees
    # both sides).
    if _statement_block_sides(base_ents, cur_ents, rep_ents, lang):
        return None

    # Decline on duplicate identities: two entities sharing an identity (e.g.
    # Java/C++/Python method overloads, re-definitions) collide silently in
    # the identity-keyed dicts below, dropping all but one — a missed-conflict
    # data-loss bug. Decline so the conflict escalates to the line/LLM resolvers.
    try:
        from capybase.adapters.abstract_parser import has_duplicate_identities
    except Exception:  # noqa: BLE001
        return None
    if (
        has_duplicate_identities(base_ents)
        or has_duplicate_identities(cur_ents)
        or has_duplicate_identities(rep_ents)
    ):
        return None

    base_by_id = {e.identity: e for e in base_ents}
    # Rename detection per side (s3m rename handler, a base entity
    # whose body reappears under a new name on a side, with the old name
    # gone, is a RENAME — not a base-kept + side-added pair.
    cur_renames, cur_removed = _detect_renames(cur_ents, base_ents, lang)
    rep_renames, rep_removed = _detect_renames(rep_ents, base_ents, lang)

    if (emit_header or emit_trailer) and not meta.get("enclosing_node_text"):
        # RR51-02 + RR51-10 (RF-947, the shared-caller fix): on the
        # metadata-free path enc_text IS current's own text, so the
        # RR-N-22 membership tests above are trivially satisfied —
        # the header line sits in the union because the union
        # CONTAINS current. Framing re-emission is legitimate here
        # only when the first line is REAL container framing; when it
        # is itself an enumerated entity body's first line (the
        # statement-block case — every side line is a statement),
        # re-emitting it duplicates the first statement ahead of the
        # merged bodies. The TRAILER is equally degenerate on this
        # path: _container_trailer's scan skips the last line
        # (assuming a container close), so on a statement block it
        # matches an interior entity's close and swallows every line
        # after it as "trailer" (probed: cur's trailing ADDITION
        # re-emitted whole). Probed through BOTH rebuild callers
        # (entity_disjoint and refactoring_aware_merge share this
        # preamble and its ctx flags); the bare-function and
        # field-decl firsts already flatten inside
        # _rebuild_container — this guard covers the plain-statement
        # firsts those guards miss.
        if any(
            (e.body or "").split("\n", 1)[0] == _header_line
            for e in (*base_ents, *cur_ents, *rep_ents)
        ):
            emit_header = False
            emit_trailer = False
            flat_bodies = True
        elif (not _header_line.strip()
              or _header_line.lstrip().startswith(
                  _comment_line_prefixes(lang))):
            # RR55-20: a COMMENT-led or blank-led first line is not
            # container framing either — tree-sitter EXCLUDES leading
            # comments from entity bodies, so the header==body-first
            # discriminator above never fires for them and the trailer
            # machinery treated the last ENTITY's own close as the
            # container close: the skip-last-line scan matched an
            # INTERIOR close and re-emitted the trailing entity
            # verbatim (Mode A, coordinator-reproduced:
            # count('void cur_fn() {') == 2 in an accepted
            # entity_disjoint merge) or the fallback appended a stray
            # unbalanced `}` past the unit gate (Mode B). The leading
            # non-entity lines are preserved as lead_lines.
            emit_header = False
            emit_trailer = False
            flat_bodies = True
            lead_lines = tuple(_enc_lines[:_first_entity_lead_end(
                _enc_lines, lang)]) if _enc_lines else ()

    return _EntityMergeCtx(
        enc_text=enc_text,
        lang=lang,
        base_text=_base_text,
        cur_text=_cur_text,
        rep_text=_rep_text,
        base_ents=base_ents,
        cur_ents=cur_ents,
        rep_ents=rep_ents,
        base_by_id=base_by_id,
        cur_renames=cur_renames,
        cur_removed=cur_removed,
        rep_renames=rep_renames,
        rep_removed=rep_removed,
        emit_header=emit_header,
        emit_trailer=emit_trailer,
        lead_lines=lead_lines,
        flat_bodies=flat_bodies,
        eol=_eol,
    )


def _agreed_deletions(ctx: "_EntityMergeCtx") -> set:
    """RF-729: the corroborated both-sides deletion set — ONE law for both
    entity walks (RR36-12: the copies drifted; RR31-04 reached only one).

    RR29-42: a base id is deleted by a side when it is absent from that
    side's canonical coverage (renames canonicalize INTO coverage — a rename
    is presence). RR31-04: enumeration ABSENCE is not deletion evidence on
    its own (a recovery quirk recurring on both sides drops a LIVE entity
    from both maps) — each agreed deletion is corroborated against the RAW
    side texts: the entity's DECLARATION line (RR36-12: never its first
    line — a decorated deletion resurrected whenever its decorator
    recurred) must be gone from BOTH. Uncorroborated → the conservative
    keep (fail-visible dead code, never fail-invisible code loss)."""
    base_ids = {e.identity for e in ctx.base_ents}
    cur_cov = {ctx.cur_renames.get(e.identity, e.identity)
               for e in ctx.cur_ents}
    rep_cov = {ctx.rep_renames.get(e.identity, e.identity)
               for e in ctx.rep_ents}
    out: set = set()
    for ident in (base_ids - cur_cov) & (base_ids - rep_cov):
        hdr = _entity_header_line(ctx.base_by_id[ident].body, ctx.lang)
        if hdr and hdr not in ctx.cur_text and hdr not in ctx.rep_text:
            out.add(ident)
    return out


def _deletion_census(declines: "list | None", deleted: set,
                     rule: str) -> None:
    """R31-F1's census, SUCCESS-ONLY (RF-729): called by a strategy at the
    moment it returns a merge, with the deletions THAT merge performed —
    the channel promises what was DONE (it once journaled the pre-
    corroboration set, before the overlap decline, under the wrong rule).
    The strategy writes into the channel list its caller handed it; the
    dispatch hands the entity walks a staging list and promotes it only
    past the identifier gate, so a gate-declined merge journals nothing."""
    if declines is None:
        return
    for ident in sorted(deleted, key=repr):
        declines.append((
            "both_sides_deleted",
            {"identity": list(ident) if isinstance(ident, tuple) else ident,
             "rule": rule}))


def _try_entity_disjoint(unit: ConflictUnit,
                          declines: "list | None" = None) -> str | None:
    """Resolve when both sides add/modify DISTINCT entities in one container.

    Git's line-diff reports a conflict whenever two sides insert at the same base
    line — but if those insertions are DIFFERENT entities (a method ``b`` on one
    side, method ``c`` on the other, both added to the same class), there is no
    real conflict at entity granularity: different ``(kind, name)`` identities
    can't clobber each other. This is the Weave/Aura win — the single most common
    real-world conflict line-level merging provably cannot resolve.

    Algorithm (all pure, no I/O, no model):
      1. Enumerate entities in base/current/replayed restricted to the enclosing
         container (the class/impl the conflict sits inside).
      2. Compute, per side, the set of entity IDENTITIES it ADDED (not in base)
         or MODIFIED (in base, body changed).
      3. If the two sides' touched identities are disjoint → merge both: emit the
         union of entities (base entities, then current's adds, then replayed's
         adds), preserving each side's relative order. No overlap ⇒ safe.
      4. Decline (return None) the moment a single entity is touched by BOTH
         sides — that's a genuine intra-entity conflict for the line/LLM resolvers.

    Declines (returns None) when the structural parser is unavailable, the conflict isn't
    inside a parseable container, or any entity overlaps. Every resolution this
    produces is STILL validated by the orchestrator before acceptance.
    """
    ctx = _prepare_entity_merge(unit)
    if ctx is None:
        return None
    base_ents, cur_ents, rep_ents = ctx.base_ents, ctx.cur_ents, ctx.rep_ents
    base_by_id = ctx.base_by_id
    enc_text, lang = ctx.enc_text, ctx.lang
    cur_renames, cur_removed = ctx.cur_renames, ctx.cur_removed
    rep_renames, rep_removed = ctx.rep_renames, ctx.rep_removed

    # Classify each renamed-away base entity:
    # - renamed by BOTH sides to the SAME new name → AGREED (not a conflict).
    # - renamed by BOTH sides to DIFFERENT new names → conflict → decline.
    # - renamed by ONE side only → flows through as that side's change.
    cur_new_by_base = {base_id: new for new, base_id in cur_renames.items()}
    rep_new_by_base = {base_id: new for new, base_id in rep_renames.items()}
    agreed_renames: set = set()  # base ids both sides renamed identically
    for base_id, cur_new in cur_new_by_base.items():
        if base_id in rep_new_by_base:
            if rep_new_by_base[base_id] != cur_new:
                return None  # both renamed the same entity differently → conflict
            # Both renamed to the same NEW NAME — but if their BODIES diverge
            # (e.g. a different string value), it's still a conflict. The name
            # check alone would let both sides' renames pass and the merge-walk
            # would emit only current's body, silently dropping replayed's
            # divergent value. Mirror the 3-way diff's cross-side body guard.
            # Use a string-PRESERVING whitespace collapse so a string-value
            # edit (return "v2" vs "v3") registers as a divergence — the
            # comment/string-stripping _body_content would blank it away.
            cur_e = next((e for e in cur_ents if e.identity == cur_new), None)
            rep_e = next((e for e in rep_ents if e.identity == cur_new), None)
            if (
                cur_e is not None
                and rep_e is not None
                and _ws_collapse(cur_e.body, lang) != _ws_collapse(rep_e.body, lang)
            ):
                return None  # same rename name, divergent bodies → conflict
            agreed_renames.add(base_id)  # both renamed it the same way → agreed
    # Union of base identities renamed away by EITHER side — these must NOT be
    # re-emitted under their old names during the merge walk.
    all_removed = cur_removed | rep_removed

    def _canon(ident, renames):
        """Map a side entity identity to its canonical base identity (rename-aware)."""
        return renames.get(ident, ident)

    def _touched(ents, renames):
        """Canonical base identities a side ADDED or MODIFIED (rename-aware)."""
        out = []
        for e in ents:
            ident = _canon(e.identity, renames)
            if e.identity in renames:
                # A rename: counts as touching the base entity it replaced.
                out.append(ident)
                continue
            prev = base_by_id.get(ident)
            if prev is None:
                out.append(e.identity)  # genuinely added
            elif e.body != prev.body:
                out.append(ident)  # modified
        return out

    cur_touched = _touched(cur_ents, cur_renames)
    rep_touched = _touched(rep_ents, rep_renames)
    # If either side touched nothing, an earlier rule (one_sided_change) would
    # have handled it. Decline to avoid duplicate logic — but guard anyway.
    if not cur_touched or not rep_touched:
        return None
    # RR29-42 + RR31-04 (RF-729: the one helper both walks share).
    deleted_by_both = _agreed_deletions(ctx)
    # CALIBRATED against the established replace contract (the RR-N-22
    # pins): a ONE-side deletion means the OTHER side still carries the
    # entity — the walk's conservative keep stands (nothing is lost).
    # Only a BOTH-sides deletion is an agreed intent the walk must
    # honor; pre-fix it resurrected as dead code in a compiling,
    # validator-passing candidate.
    # Agreed ADDITIONS: an entity both sides ADDED with the same body is an
    # agreed change, not a conflict (mirrors ``agreed_renames`` for renames).
    # Without this, a shared addition landed in both touched sets, counted as
    # overlap, and the merge wrongly declined even though the only real conflict
    # was the distinct additions (which are disjoint by construction).
    agreed_additions: set = set()
    overlap_ids = set(cur_touched) & set(rep_touched)
    for ident in overlap_ids:
        if ident in base_by_id:
            continue  # a base entity both touched — handled by agreed_renames
        cur_e = next((e for e in cur_ents if e.identity == ident), None)
        rep_e = next((e for e in rep_ents if e.identity == ident), None)
        if (
            cur_e is not None
            and rep_e is not None
            and _ws_collapse(cur_e.body, lang) == _ws_collapse(rep_e.body, lang)
        ):
            agreed_additions.add(ident)
    # Overlap → genuine intra-entity conflict — UNLESS both sides made the SAME
    # rename (agreed change) or the SAME addition (agreed), which is not a
    # conflict. Decline for the line/LLM path otherwise.
    overlap = set(cur_touched) & set(rep_touched)
    if overlap - agreed_renames - agreed_additions:
        return None

    # Disjoint: build the merged container. Start from base's entities, apply
    # each side's modifications/renames in place, then append additions.
    cur_by_canon = {_canon(e.identity, cur_renames): e for e in cur_ents}
    rep_by_canon = {_canon(e.identity, rep_renames): e for e in rep_ents}
    cur_touched_set = set(cur_touched)
    rep_touched_set = set(rep_touched)
    merged_ids: list = []
    seen: set = set()
    for e in base_ents:
        ident = e.identity
        # RR29-42: both sides deleted it — the agreed deletion stands
        # (the walk previously re-emitted it verbatim: dead code
        # resurrected in a compiling candidate).
        if ident in deleted_by_both:
            continue
        # Skip base entities renamed away — the renamed version is emitted below
        # via the side's entity list, so we must NOT also keep the old name.
        if ident in all_removed:
            # Emit the renamed version (whichever side renamed it); mark seen so
            # the side's copy isn't appended again as an "addition".
            # RR51-01: prefer the side that RENAMED. The old
            # `cur_by_canon.get(ident) or rep_by_canon.get(ident)`
            # preferred cur's canonical entry whenever it exists —
            # under a one-sided REP rename (cur keeps the entity under
            # the old name) cur's entry IS the old-name keeper, so the
            # walk emitted the old name and rep's renamed entity was
            # skipped below as "already emitted" when it never was:
            # the rename silently dropped in a compiling,
            # duplicate-check-passing candidate (probed end-to-end).
            # The or-preference is only correct for AGREED renames,
            # where both canonical entries are the same new-name
            # entity; for cur-only renames the cur-first preference
            # was already right.
            if ident in rep_new_by_base and ident not in cur_new_by_base:
                renamed = rep_by_canon.get(ident)
            else:
                renamed = cur_by_canon.get(ident) or rep_by_canon.get(ident)
            if renamed is not None:
                merged_ids.append(renamed)
                seen.add(ident)
            continue
        # Touched sets are disjoint (checked above), so at most one side
        # MODIFIED this entity. Take the modified version when present; else
        # the unchanged base version (both sides kept it as-is).
        if ident in cur_touched_set:
            merged_ids.append(cur_by_canon[ident])
        elif ident in rep_touched_set:
            merged_ids.append(rep_by_canon[ident])
        else:
            merged_ids.append(e)  # unchanged by either side
        seen.add(ident)
    # Append additions: current's new entities first (preserving its order), then
    # replayed's. Renamed entities were already emitted above (under their new
    # name via the renamed= path), so skip them here to avoid duplication.
    for e in cur_ents:
        canon = _canon(e.identity, cur_renames)
        if e.identity in cur_renames:
            continue  # already emitted via the renamed-away path
        if canon not in seen:
            merged_ids.append(e)
            seen.add(canon)
    for e in rep_ents:
        canon = _canon(e.identity, rep_renames)
        if e.identity in rep_renames:
            continue  # already emitted via the renamed-away path
        if canon not in seen:
            merged_ids.append(e)
            seen.add(canon)

    # Name-collision guard (see _has_name_collision): decline if two merged
    # entities would share the same resulting (kind, name).
    if _has_name_collision(merged_ids):
        return None

    # Reconstruct the container text. The enclosing node's text is the source of
    # truth for its non-entity framing (class header, impl braces, indentation).
    # We splice the merged entity bodies back into that framing — the framing
    # itself only when it sat in the REPLACED region (RR-N-22).
    merged = _rebuild_container(
        enc_text, [e.body for e in merged_ids], lang,
        emit_header=ctx.emit_header, emit_trailer=ctx.emit_trailer,
        lead_lines=ctx.lead_lines, flat_bodies=ctx.flat_bodies,
        eol=ctx.eol)
    if merged is not None:
        _deletion_census(declines, deleted_by_both, "entity_disjoint")
    return merged


def _entity_header_line(body: str, lang: str | None = None) -> str:
    """The DECLARATION line of an entity body, stripped.

    A rename changes this line (``def foo`` → ``def bar``); a body-only modify
    leaves it identical to base. So the header line is the discriminator between
    a rename and a body modification. Stripped so incidental indentation doesn't
    mask a match. RR36-10/RR36-12: found by SHAPE (the canonical
    :func:`abstract_parser.declaration_line_index`), never as the first
    non-blank line — a decorated body's first line is ``@property``, shared by
    every property (the agreed-deletion corroboration then failed whenever the
    decorator recurred, and the composition swapped decorators, not names).
    """
    from capybase.adapters.abstract_parser import declaration_line_index
    lines = (body or "").splitlines()
    d = declaration_line_index(lines, lang)
    if d < len(lines) and lines[d].strip():
        return lines[d].strip()
    for line in lines:
        if line.strip():
            return line.strip()
    return ""


def _compose_entity(renamer, modifier, lang: str | None = None) -> "Entity":
    """Build a composed entity: ``renamer``'s header line + ``modifier``'s body.

    The result has the NEW name (from the renamer's header) and the MODIFIED body
    content (from the modifier). The modifier's header line is replaced by the
    renamer's; the rest of the modifier's body (the changed lines) is kept
    verbatim. Returns a new Entity with the composed body and the renamer's
    identity. ``span`` is carried from the modifier (the body's position).
    """
    from capybase.adapters.abstract_parser import declaration_line_index
    from capybase.adapters.structural import Entity

    ren_header = _entity_header_line(renamer.body, lang)
    mod_lines = (modifier.body or "").split("\n")
    # Replace the modifier's DECLARATION line (RR36-10: never its first
    # non-blank line — on a decorated body that is the decorator, and the
    # swap shipped the edit under the OLD name) with the renamer's,
    # preserving the modifier's indentation on that line.
    d = declaration_line_index(mod_lines, lang)
    if d < len(mod_lines) and mod_lines[d].strip():
        ln = mod_lines[d]
        indent = ln[: len(ln) - len(ln.lstrip(" \t"))]
        composed = list(mod_lines)
        if ren_header:
            composed[d] = indent + ren_header
    else:
        composed = [ren_header]
    new_body = "\n".join(composed)
    return Entity(
        kind=renamer.kind, name=renamer.name, body=new_body,
        span=modifier.span,
    )


def _try_refactoring_aware_merge(unit: ConflictUnit,
                                 declines: "list | None" = None) -> str | None:
    """Compose a rename + body-modify that both touch the SAME entity (§3.2 RefMerge).

    ``_try_entity_disjoint`` resolves when the two sides touch DIFFERENT entities.
    It DECLINES when they touch the SAME canonical entity (overlap) — that's a
    genuine conflict for the line/LLM resolvers UNLESS the overlap decomposes into
    orthogonal refactoring intents:

      - Side A RENAMED an entity (new header, body content identical to base).
      - Side B MODIFIED that entity's body (header identical to base, body changed).

    Both touch the same canonical identity → overlap. But the changes are
    orthogonal (one moved the name, one changed the body), so they compose: take
    the renamer's header + the modifier's body. This is exactly the RefMerge
    pattern (normalize → merge → reapply), specialized to renames.

    Declines (returns None) when:
      - the parser/container is unavailable (same preconditions as entity_disjoint),
      - the overlap is NOT a clean {rename, modify} partition (both modified the
        body, both renamed differently, a signature change touched the header on
        both, or an entity was touched in an unclassifiable way),
      - composition would be ambiguous.

    The algorithm reuses ``_detect_renames`` for rename detection and the same
    entity enumeration as entity_disjoint. It runs ONLY when entity_disjoint
    already declined (it's dispatched immediately after), so its re-parse cost is
    paid only on the hard overlap tail.
    """
    ctx = _prepare_entity_merge(unit)
    if ctx is None:
        return None
    base_ents, cur_ents, rep_ents = ctx.base_ents, ctx.cur_ents, ctx.rep_ents
    base_by_id = ctx.base_by_id
    enc_text, lang = ctx.enc_text, ctx.lang
    cur_renames, rep_renames = ctx.cur_renames, ctx.rep_renames

    def _is_pure_rename(side_ents, renames, ent):
        """True if ``ent`` is a rename whose body content == the base entity's.

        Compares the bodies EXCLUDING the header line (a rename changes the
        header by definition) using the string-PRESERVING
        :func:`_ws_collapse` — not the string-blanking :func:`_body_content`.
        Without string preservation, a rename that ALSO edits a string value
        (``return "hello"`` → ``return "world"``) is misclassified as a pure
        rename and the value change is silently dropped. Mirrors the same
        string-preservation fix already applied in :func:`_try_entity_disjoint`.
        """
        if ent.identity not in renames:
            return False
        base_id = renames[ent.identity]
        base_e = base_by_id.get(base_id)
        if base_e is None:
            return False
        # Forward ``lang`` so one-liner headers are stripped correctly: a Rust
        # one-liner ``fn foo() -> i32 { BODY }`` has no ':', so the default
        # ``lang=None`` (Python colon-branch) leaves the header intact and the
        # renamed-vs-base comparison always differs — the rename is never
        # recognized, forcing an unnecessary LLM escalation. Multi-line bodies
        # are unaffected (they take the lang-independent first-line-drop path).
        return _body_below_header(ent.body, lang) == _body_below_header(base_e.body, lang)

    def _is_body_modify(ent):
        """True if ``ent`` has the same identity as a base entity, the same header
        line, but changed body content (a body-only modification — NOT a signature
        change)."""
        base_e = base_by_id.get(ent.identity)
        if base_e is None:
            return False  # not a base entity → it's an addition, not a modify
        if (_entity_header_line(ent.body, lang)
                != _entity_header_line(base_e.body, lang)):
            return False  # header changed → signature change, not body-only
        return _body_content(ent.body, lang) != _body_content(base_e.body, lang)

    def _touched(side_ents, renames):
        """Canonical base identities a side touched (rename-aware), as Entity objs
        keyed by canonical id — reusing entity_disjoint's notion of 'touched'."""
        out = {}
        for e in side_ents:
            canon = renames.get(e.identity, e.identity)
            if e.identity in renames:
                out[canon] = e
                continue
            prev = base_by_id.get(canon)
            if prev is None or e.body != prev.body:
                out[canon] = e
        return out

    cur_touched = _touched(cur_ents, cur_renames)
    rep_touched = _touched(rep_ents, rep_renames)
    overlap = set(cur_touched) & set(rep_touched)
    if not overlap:
        return None  # no overlap → entity_disjoint already handled (or declined for other reasons)

    # For each overlapping entity, classify the pair and build a composition.
    # If ANY overlapping entity can't be cleanly composed, decline entirely.
    compositions: dict = {}  # base_id → composed Entity
    for base_id in overlap:
        cur_e = cur_touched[base_id]
        rep_e = rep_touched[base_id]
        cur_rename = _is_pure_rename(cur_ents, cur_renames, cur_e)
        rep_rename = _is_pure_rename(rep_ents, rep_renames, rep_e)
        cur_modify = _is_body_modify(cur_e)
        rep_modify = _is_body_modify(rep_e)
        # Need exactly one rename and one body-modify.
        if cur_rename and rep_modify and not rep_rename and not cur_modify:
            compositions[base_id] = _compose_entity(cur_e, rep_e, lang)
        elif rep_rename and cur_modify and not cur_rename and not rep_modify:
            compositions[base_id] = _compose_entity(rep_e, cur_e, lang)
        else:
            # Both modified body, both renamed, a signature change, an addition,
            # or an unclassifiable touch → genuine conflict, decline.
            return None

    # All overlapping entities composed cleanly. Now build the merged container
    # the same way entity_disjoint does, substituting composed entities for the
    # overlapping ones and taking single-side touches otherwise. Non-overlapping
    # touched entities and additions flow through unchanged from entity_disjoint's
    # logic (we re-derive the walk here for clarity, since this path only fires on
    # the overlap tail).
    # RR29-42 + RR31-04 at the mirror (RF-729/RR36-12): the SAME helper as
    # the main walk — this walk once kept a private enumeration-only copy
    # that never got RR31-04's corroboration (a parse gap on both sides
    # silently dropped a live entity). One-side deletions keep the
    # conservative keep (the RR-N-22 replace contract).
    _m_deleted_both = _agreed_deletions(ctx)
    seen: set = set()
    merged_ids: list = []
    # Walk base entities in order; substitute composed/touched versions.
    for e in base_ents:
        ident = e.identity
        if ident in _m_deleted_both:
            continue  # both sides deleted it — the deletion stands
        if ident in compositions:
            merged_ids.append(compositions[ident])
            seen.add(ident)
        elif ident in cur_touched and ident not in rep_touched:
            merged_ids.append(cur_touched[ident])
            seen.add(ident)
        elif ident in rep_touched and ident not in cur_touched:
            merged_ids.append(rep_touched[ident])
            seen.add(ident)
        else:
            merged_ids.append(e)
            seen.add(ident)
    # Append additions (entities in a side not in base and not seen).
    for e in cur_ents:
        canon = cur_renames.get(e.identity, e.identity)
        if canon not in base_by_id and canon not in seen:
            merged_ids.append(e)
            seen.add(canon)
    for e in rep_ents:
        canon = rep_renames.get(e.identity, e.identity)
        if canon not in base_by_id and canon not in seen:
            merged_ids.append(e)
            seen.add(canon)

    # Name-collision guard (see _has_name_collision): decline if two merged
    # entities would share the same resulting (kind, name). The compose step
    # can rename an entity to a name the other side independently added.
    if _has_name_collision(merged_ids):
        return None

    # RR-N-22: the framing only when it sat in the REPLACED region
    # (the same emission law as entity_disjoint — shared ctx flags).
    merged = _rebuild_container(
        enc_text, [e.body for e in merged_ids], lang,
        emit_header=ctx.emit_header, emit_trailer=ctx.emit_trailer,
        lead_lines=ctx.lead_lines, flat_bodies=ctx.flat_bodies,
        eol=ctx.eol)
    if merged is not None:
        _deletion_census(declines, _m_deleted_both, "refactoring_aware_merge")
    return merged


def _inner_anchor(enclosing_text: str) -> tuple[int, int] | None:
    """A span anchored inside a container's body (for inner entity enumeration).

    The second non-blank line of the enclosing text reliably sits inside the
    class/impl body (the first line is the header). Returns that line's span so
    :func:`enumerate_entities` descends into the container's body. None when the
    container has no body lines (degenerate).
    """
    lines = enclosing_text.split("\n")
    body_line = None
    for i, line in enumerate(lines):
        if i == 0:
            continue  # header
        if line.strip():
            body_line = i
            break
    if body_line is None:
        return None
    return (body_line, body_line)


def _rebuild_container(
    enclosing_text: str, entity_bodies: list[str], language: str,
    *, emit_header: bool = True, emit_trailer: bool = True,
    lead_lines: tuple = (), flat_bodies: bool = False,
    eol: str = "\n",
) -> str | None:
    """Rebuild a container's text from its framing + the merged entity bodies.

    The enclosing node text (e.g. ``class C:\\n    def a(): ...\\n    def b(): ...``)
    carries the container's framing — the header line (``class C:`` /
    ``impl S {``), its braces, and the indentation convention. We extract that
    framing (everything before the first entity and after the last) and splice in
    the merged entity bodies, preserving the original indentation prefix.

    This is intentionally conservative: it only works for a SINGLE contiguous
    entity block inside a container (the common case — a class/impl body or a
    module-level def run). If the framing can't be cleanly identified, it
    returns None so the resolver declines and the LLM handles it.

    TRAILER PRESERVATION: content between the last entity and the container's
    close brace (a trailing comment, attribute, blank-separated note) that was
    present in the enclosing text is preserved — it sat in all three sides and
    dropping it is silent data loss. The trailer is the run of lines after the
    last entity's content up to and including the closing brace.

    RR-N-22 — THE FRAMING EMISSION LAW: ``emit_header``/``emit_trailer`` gate
    the framing, decided by the CALLER from where the framing sits relative to
    the region the rule's text replaces (``_prepare_entity_merge`` computes
    both). Framing in the REPLACED region (the refined hunk sides, or the raw
    side texts when unrefined) must be re-emitted — the rule text is its only
    carrier. Framing in the KEPT region (the refined_placement flanks the
    composition re-attaches, or the file above/below an inner marker span) must
    NOT be — re-emitting it duplicated the container (a nested class
    redefinition in python, a doubled close brace in rust). The body indent
    prepends regardless: the bodies always land inside the container.
    """
    enc_lines = enclosing_text.split("\n")
    if not enc_lines:
        return None
    # When the enclosing node is itself a FUNCTION (``def``/``fn``/``func``/
    # ``fun``/``function`` leading the header, possibly visibility/async-
    # prefixed), the conflict is inside a bare top-level function — NOT a
    # class/impl container. The entity bodies ARE the whole output (joined at
    # module level), and the function's own header must NOT be re-emitted as a
    # wrapper (that produced ``def foo():\\n    def foo():`` — a nested/
    # recursive malformation). Only a real container (class/impl/struct)
    # warrants the header+trailer splice below.
    if _is_bare_function_header(enc_lines[0]):
        # Bare-function conflict: emit the entity bodies flat, separated by a
        # blank line (module-level convention), no wrapper.
        return (eol + eol).join(entity_bodies) if entity_bodies else ""
    # A flat module of top-level fields (const/static/let/type/var) is NOT a
    # container with framing — there's no class/impl header to splice around.
    # Treating the first field as a "header" and re-emitting it would duplicate
    # the field definition. Emit flat like the bare-function case.
    if _first_real_keyword(enc_lines[0]) in _FIELD_DECL_KEYWORDS:
        return (eol + eol).join(entity_bodies) if entity_bodies else ""
    # RR55-20/23: the GUARD-FORCED seats (statement blocks — the first
    # line is an entity body's own first line, or a comment/blank run
    # tree-sitter excludes from every body) emit FLAT like the
    # bare-function/field paths above: body_indent reads enc line 1,
    # which on a multi-line statement block is the statement's own
    # continuation indent, and prepending it to every merged entity's
    # first line corrupts the splice (RR55-23, probed: 4 stray
    # spaces). lead_lines (the preserved comment/blank run) ride at
    # the top verbatim — dropping them is silent data loss.
    if flat_bodies:
        parts = [ln for ln in lead_lines]
        parts.extend(entity_bodies)
        return eol.join(parts) if parts else ""
    # The body indent is the leading whitespace of the first body line (the
    # convention under which the container's entities nest). tree-sitter's entity
    # body slice EXCLUDES this leading indent on the def/header line but KEEPS
    # the internal indentation, so we prepend the indent to the FIRST line of
    # each body only — internal lines already carry correct relative indentation.
    body_indent = ""
    for line in enc_lines[1:]:
        if line.strip():
            body_indent = line[: len(line) - len(line.lstrip(" \t"))]
            break
    # The header is line 0. The trailer is the container's OWN closing brace (for
    # brace languages) PLUS any non-entity content between the last entity and
    # that brace (a trailing comment / attribute present in all sides). We can't
    # take method bodies' own closing braces (``    }``) — only the trailing run
    # after the last entity. Locate where the last entity ends in the enclosing
    # text and take everything from there to the container's close.
    header = enc_lines[0]
    trailer_lines = (
        _container_trailer(enc_lines, entity_bodies, language)
        if emit_trailer else [])
    out = [header] if emit_header else []
    for body in entity_bodies:
        blines = body.split("\n")
        if blines:
            # Prepend the container's body indent to the def/header line only.
            blines[0] = body_indent + blines[0] if blines[0].strip() else blines[0]
        out.append(eol.join(blines))
    out.extend(trailer_lines)
    return eol.join(out)


def _container_trailer(
    enc_lines: list[str], entity_bodies: list[str], language: str | None
) -> list[str]:
    """The trailing lines of a container after its last entity, up to the close.

    For brace languages this is the run of lines from just after the last
    entity's content through the container's closing ``}``/``};`` — preserving
    any trailing comment / attribute that sat between the last entity and the
    close (present in all three sides; dropping it was silent data loss). For
    Python (no closing brace) there is no trailer.

    Falls back to the prior single-line behavior (just the ``}``/``};`` line)
    when the last entity's end can't be located, so behavior is unchanged for
    shapes the locator can't handle.
    """
    if language == "python" or not enc_lines:
        return []
    # The close is the last NON-BLANK line, as the preamble reads it. A
    # container text may end in blank lines ("}\n\n" → ["}", ""]): read
    # literally, the last line is no close, the locator answered [], and a
    # rebuild whose emit_trailer the preamble had set lost the close brace
    # and the trailer whole. The lines after the close are no trailer.
    close_idx = len(enc_lines) - 1
    while close_idx > 0 and not enc_lines[close_idx].strip():
        close_idx -= 1
    enc_lines = enc_lines[:close_idx + 1]
    last = enc_lines[-1]
    if last.strip() not in ("}", "};"):
        return []  # not a brace-closed container
    # Locate the last entity's LAST line within the enclosing text. Entity bodies
    # are dedented; in the enclosing text they appear indented by body_indent.
    # Match the last non-blank line of the last entity body (stripped) against
    # the enclosing lines to find where the entity block ends.
    if not entity_bodies:
        return [last]
    # The enclosing text is the BASE version; the merged entity_bodies include
    # additions that aren't in it. Find the LAST entity whose last line IS
    # present in the enclosing text (the last BASE entity) and take the trailer
    # from just after it. Build a set of needles (last stripped line of each body)
    # and scan the enclosing lines (excluding the closing brace) from the end.
    needles = {
        next((ln for ln in reversed(body.split("\n")) if ln.strip()), "").strip()
        for body in entity_bodies
    }
    needles.discard("")
    # RR55-20 Mode A (belt-and-suspenders): the scan below assumed the
    # last line is a CONTAINER close; on a statement block it is the
    # last ENTITY's own close, so the scan matched an INTERIOR close
    # and the "trailer" window swallowed the trailing entity whole. A
    # genuine trailer window (between the last entity and the close)
    # can never contain a merged entity's own FIRST line — refuse the
    # swallow when one does.
    firsts = {
        next((ln for ln in body.split("\n") if ln.strip()), "").strip()
        for body in entity_bodies
    }
    firsts.discard("")
    end_idx = -1
    for idx in range(len(enc_lines) - 2, 0, -1):  # skip the closing brace line
        if enc_lines[idx].strip() in needles:
            end_idx = idx
            break
    if end_idx >= 0 and any(
            ln.strip() in firsts
            for ln in enc_lines[end_idx + 1:len(enc_lines) - 1]):
        return []  # the window swallows an entity — not a trailer
    if end_idx < 0:
        # The merged last entity's last line isn't in the base enclosing text —
        # the last base entity was renamed/replaced. Falling back to just ``[last]``
        # would silently drop any trailing comment/attribute between the last
        # entity and the close brace. Recover the trailer by scanning backwards
        # from the close brace through trailing comment/blank lines: a comment
        # line (per the language's comment markers) or a blank line is trailer;
        # the first non-comment, non-blank line is the last entity's close.
        # The module's own marker map, as the lead run and the swallow
        # guard read it: the adapter's has no star-space continuation
        # line, and a documentation block above the close stopped the
        # scan at its first one.
        prefixes = _comment_line_prefixes(language)
        trailer_start = len(enc_lines) - 1  # the close brace line
        for idx in range(len(enc_lines) - 2, 0, -1):  # skip header (idx 0)
            stripped_ln = enc_lines[idx].strip()
            if not stripped_ln:
                trailer_start = idx
                continue
            if any(stripped_ln.startswith(p) for p in prefixes):
                trailer_start = idx
                continue
            break  # hit the last entity's content; stop
        # RR55-20 Mode B: the fallback's ``[close]`` is a STRAY brace
        # when the "container" is a statement block — its entities sit
        # at the close's own indentation (column 0) and the final line
        # IS the last entity's close, already re-emitted in the merged
        # bodies. A real container nests its entities (a nonzero
        # body_indent); at column 0 with the last line matching a
        # body's own close there is no trailer to emit.
        _indent = ""
        for _ln in enc_lines[1:]:
            if _ln.strip():
                _indent = _ln[: len(_ln) - len(_ln.lstrip(" \t"))]
                break
        if not _indent and last.strip() in needles:
            return []
        return enc_lines[trailer_start:]
    # Trailer = everything after the last base entity's last line, through close.
    return enc_lines[end_idx + 1:]


# ---------------------------------------------------------------------------
# S28-150: rename-family engagement telemetry
# ---------------------------------------------------------------------------

_IDENT_TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _line_identifier_only(a: str, b: str) -> bool:
    """True when two lines differ ONLY in identifier tokens.

    Blanking every identifier must make the lines equal (same keywords,
    punctuation, literals, layout) while the raw lines differ — the
    conservative core of the rename-shape census heuristic. ``foo(bar)``
    vs ``foo()`` does NOT count (an identifier disappeared, changing the
    blanked forms).
    """
    return (a != b
            and _IDENT_TOKEN_RE.sub("X", a) == _IDENT_TOKEN_RE.sub("X", b))


def _identifier_only_pair_count(base_text: str, side_text: str) -> int:
    """Changed line pairs (base vs one side) that differ only in identifiers."""
    b = (base_text or "").split("\n")
    s = (side_text or "").split("\n")
    n = 0
    for tag, i1, i2, j1, j2 in line_matcher(b, s).get_opcodes():
        if tag != "replace" or (i2 - i1) != (j2 - j1):
            continue
        for k in range(i2 - i1):
            if _line_identifier_only(b[i1 + k], s[j1 + k]):
                n += 1
    return n


def _rename_engagement_probe(unit: ConflictUnit) -> dict | None:
    """Classify WHY the rename family did not engage on a rename-shaped unit.

    S28-150 (the clickhouse-0018/cython-0147 class): rename-shaped cases
    whose journals show structural skipping with "no rule applied" — the
    S28-135-activated family never attempted, and the decline was silent,
    leaving the fuzzy-rename extension decision blind. Returns None when
    the unit is NOT rename-shaped (fewer than 3 identifier-only changed
    line pairs on both sides — the census heuristic); otherwise a compact
    report mirroring ``_prepare_entity_merge``'s precondition prefix:
    language support, per-side parse success, entity counts, duplicate
    identities, and detected rename counts. Journal-only — no behavior.
    """
    lang = unit.language
    meta = getattr(unit, "structural_metadata", {}) or {}
    # the family's own preparation (the refined hunk sides when diff3
    # recorded one — the raw base is the WHOLE stage-1 file — and the
    # one-line law): the probe diagnoses what the family actually sees
    base_t, cur_t, rep_t, _eol = _entity_merge_side_texts(unit)
    cur_pairs = _identifier_only_pair_count(base_t, cur_t)
    rep_pairs = _identifier_only_pair_count(base_t, rep_t)
    if max(cur_pairs, rep_pairs) < 3:
        return None
    out: dict = {
        "identifier_only_pairs": {"current": cur_pairs, "replayed": rep_pairs},
        "language": lang,
        "language_supported": lang in _ENTITY_MERGE_LANGUAGES,
        "enclosing_metadata": bool(meta.get("enclosing_node_text")),
    }
    if not out["language_supported"]:
        out["stage"] = "language_unsupported"
        return out
    try:
        from capybase.adapters import structural
        base_ents = structural.enumerate_entities(base_t, lang)
        cur_ents = structural.enumerate_entities(cur_t, lang)
        rep_ents = structural.enumerate_entities(rep_t, lang)
    except Exception:  # noqa: BLE001 — probe is advisory
        out["stage"] = "enumeration_error"
        return out
    if base_ents is None or cur_ents is None or rep_ents is None:
        out["stage"] = "parse_failed"
        return out
    out["base_entities"] = len(base_ents)
    out["current_entities"] = len(cur_ents)
    out["replayed_entities"] = len(rep_ents)
    ctx = _prepare_entity_merge(unit)
    if ctx is None:
        # Past a successful parse only two declines remain — the
        # statement-block law and the duplicate-identity law — and they
        # point OPPOSITE ways for the decision this probe feeds, so the
        # stage names which fired: the same predicates, in the
        # preamble's order, over the enumeration above (the family's
        # own preparation). The generic stage stays for the one corner
        # the predicates cannot see: a decline decided on the preamble's
        # anchored re-enumeration (<=1 top-level entity per side), whose
        # entity sets this probe never holds.
        if _statement_block_sides(base_ents, cur_ents, rep_ents, lang):
            out["stage"] = "statement_block_decline"
            return out
        try:
            from capybase.adapters.abstract_parser import (
                has_duplicate_identities as _has_dups)
            if any(_has_dups(es)
                   for es in (base_ents, cur_ents, rep_ents)):
                out["stage"] = "duplicate_identity_decline"
                return out
        except Exception:  # noqa: BLE001 — probe is advisory
            pass
        out["stage"] = "enumeration_precondition_failed"
        return out
    out["stage"] = "enumerated"
    out["current_renames"] = len(ctx.cur_renames)
    out["replayed_renames"] = len(ctx.rep_renames)
    return out
