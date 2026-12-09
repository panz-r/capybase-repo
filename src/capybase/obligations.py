"""Side-obligation contract: what each side did, as line-level obligations.

Before the LLM resolves a conflict, the orchestrator derives a compact set of
invariants per side (what it ADDED, CHANGED, or REMOVED vs base). The contract
serves two purposes:

1. **Prompt grounding.** The resolve prompt shows the model a "must preserve"
   block per side (``CURRENT must preserve: added scheduler; changed port to
   9090``), so the model knows the *load-bearing* changes — not just the raw
   side text. This is finer than the conflict-shape label
   :func:`merge_intent.direction` already emits.

2. **Post-merge validation.** :class:`ObligationValidator` checks the candidate
   against the obligations: a side's *added* or *changed* content must appear in
   the resolution (a deliberate deletion is honored, not flagged). This catches
   the failure modes the token-set/verbatim heuristics miss: a dropped
   *modification* of an existing line (no new distinctive token) and a dropped
   *block* relocated or lost.

Everything here is a pure function of the three side texts (base/current/
replayed) — no git, no model, no I/O — so it's exhaustively unit-testable. The
diff is histogram-based (:mod:`capybase.diff`, no new dependencies), matching the resolver and
:mod:`merge_intent`.

Shared introductions: a token that stands in both sides' ADDED lines and in
neither the base nor the file outside the conflict block is something the
two additions have in common — two names, numbers or slots they both chose.
It is a fact about the text and nothing more (whether the additions can share
it is not derived here): the resolve prompt states it, and the satisfied-check
stops reading an added line that was kept with that token changed as a line
that was dropped.

The replace-opcode gap: no existing helper returns BOTH the removed base lines
AND the replacement for a ``replace``. :func:`extract_obligations` does, so a
modification is captured as ``changed`` with both halves — the load-bearing case
the older validators structurally cannot see.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from capybase.conflict_model import (
    SIDE_LABEL_CURRENT_UPSTREAM, SIDE_LABEL_REPLAYED)
from capybase.diff import line_matcher


@dataclass(frozen=True)
class SideObligations:
    """What ONE side did vs base, as line-level obligations.

    ``added``: whole lines the side inserted (not present in base). ``changed``:
    base lines the side replaced, each as ``(old_base_line, new_side_line)``.
    ``removed``: base lines the side cleanly deleted. Each list holds the actual
    line *content* (stripped of trailing newlines), not indices — so the
    validator can check membership in the resolution and the prompt can render
    them. ``empty`` is a convenience for a side that changed nothing.
    """

    added: list[str] = field(default_factory=list)
    changed: list[tuple[str, str]] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)

    @property
    def empty(self) -> bool:
        return not (self.added or self.changed or self.removed)

    def summary_lines(self) -> list[str]:
        """A compact human-readable rendering of the obligations.

        Used by the prompt's "must preserve" block and the review bundle. Each
        obligation is rendered with clear visual separation: ``changed`` uses a
        two-line from/to format so small models don't blend the old and new
        states (the single-line ``old -> new`` format wraps and confuses on long
        values). Content is truncated so a large block stays legible. Empty →
        an empty list (the caller omits the block).
        """
        out: list[str] = []
        for ln in self.added:
            out.append(f"added {_trunc(ln)}")
        for old, new in self.changed:
            out.append(f"changed:")
            out.append(f"  from: {_trunc(old)}")
            out.append(f"  to:   {_trunc(new)}")
        for ln in self.removed:
            out.append(f"removed {_trunc(ln)}")
        return out


@dataclass(frozen=True)
class Obligations:
    """Both sides' obligations vs base.

    ``shared``: the tokens both sides' ``added`` lines introduce — in
    neither the base nor the file outside the conflict block. Empty for a
    conflict whose additions introduce nothing in common, and for an
    :class:`Obligations` built by hand. ``language`` is the unit's: strings
    and comments are masked in it, and the mask reads a C directive as a
    comment under the default family.
    """

    current: SideObligations
    replayed: SideObligations
    shared: frozenset[str] = frozenset()
    language: str | None = None


def extract_obligations(unit: "object") -> Obligations:
    """Derive the per-side obligation contract for a conflict unit.

    Diffs each side against the base via :mod:`capybase.diff`. Pure; never raises
    (a unit with missing side text yields empty obligations).

    **Base scoping** (critical for multi-hunk files): ``unit.base.text`` is the
    *entire merge-base file* (the git stage-1 blob), while ``current`` and
    ``replayed`` are just the conflict region's lines. Diffing the whole-file
    base against a narrow hunk produces garbage obligations — "removed:
    everything except these 3 lines" — which actively misleads the model. When
    diff3 refinement is available (``unit.refined_sides``), the refined base is
    the same shape (hunk interior) as the sides, so the diff is meaningful.
    Falls back to the raw ``unit.base.text`` when no refinement is recorded
    (single-hunk conflicts where base == whole file are still correct because
    the sides also span the whole region in that case).

    Returns an :class:`Obligations` carrying the current (upstream) and replayed
    side obligations. An unchanged side yields empty obligations (it conceded —
    nothing to preserve beyond base).
    """
    # Prefer the diff3-refined sides: the refined base is scoped to the conflict
    # hunk (same shape as current/replayed), so the obligation diff is accurate.
    # Without refinement, unit.base.text is the whole merge-base file — fine for
    # single-hunk conflicts where the whole file IS the conflict region, but
    # garbage for multi-hunk files where the hunk is a small slice.
    refined = None
    try:
        refined = unit.refined_sides
    except (AttributeError, TypeError):
        pass
    # RR27-11: the contract above says NEVER RAISES — a malformed
    # refined_sides (a dict, a wrong-length sequence) crashed the
    # bare unpack; anything but a 3-element list/tuple falls back to
    # the raw side texts (the refinement is an optimization, not a
    # precondition).
    if isinstance(refined, (list, tuple)) and len(refined) == 3:
        current, base, replayed = refined
    else:
        base = _text(unit, "base")
        current = _text(unit, "current")
        replayed = _text(unit, "replayed")
        # RF-760/RR38-32: the fallback's old parenthetical ("base ==
        # whole file is still correct for single-hunk conflicts")
        # holds ONLY when the sides span the whole region — the
        # extractor's marker sides are ALWAYS hunk interiors and ONE
        # base_side is shared across every block, so an ordinary hunk
        # in a larger file diffed whole-base-vs-hunk produced the
        # garbage the intro paragraph itself condemns (298 false
        # "removed", the revert-detection leg structurally inert, the
        # human acceptance report flooded uncapped). The marker
        # block's OWN base interior (diff3) is the exact-scope base;
        # without one, a base far exceeding the sides' scale declines
        # to region-scoped mode — the ADDED leg is scope-correct (a
        # side line absent from the whole base is genuinely added)
        # and the removed/changed legs, computable only against a
        # same-scope base, are honestly empty rather than garbage. A
        # base at the sides' own scale (the legitimate fully-
        # conflicted file) keeps the whole-region diff.
        if getattr(unit, "unit_kind", "") == "text_marker_block":
            marker_base = getattr(unit, "marker_base_text", "")
            if marker_base:
                base = marker_base
            elif _base_far_exceeds_sides(base, current, replayed):
                cur = _added_only(base, current)
                rep = _added_only(base, replayed)
                return Obligations(
                    current=cur, replayed=rep,
                    shared=_shared_introductions(unit, base, cur.added, rep.added),
                    language=getattr(unit, "language", None))
    cur = _side_obligations(base, current)
    rep = _side_obligations(base, replayed)
    return Obligations(
        current=cur,
        replayed=rep,
        shared=_shared_introductions(unit, base, cur.added, rep.added),
        language=getattr(unit, "language", None),
    )


#: A token for the introductions: a number with its sign when it is written
#: with one, or an identifier. Punctuation carries nothing.
_TOKEN_RE = re.compile(r"-?\d+(?:\.\d+)?|[A-Za-z_]\w*")


def _token_list(text: str, language: str | None) -> list[str]:
    """The identifiers and numbers of ``text``, in order, read with strings
    and comments masked: a number inside either is prose, not a value."""
    from capybase.brace_utils import masked_lines
    return _TOKEN_RE.findall("\n".join(masked_lines(text or "", language)))


def _tokens(text: str, language: str | None) -> set[str]:
    return set(_token_list(text, language))


def _outside_the_block(unit) -> str:
    """The unit's file text with its own conflict block left out. Without a
    block to leave out, the whole text is what is known."""
    original = getattr(unit, "original_worktree_text", "") or ""
    span = getattr(unit, "marker_span", None)
    if not isinstance(span, (tuple, list)) or len(span) != 2:
        return original
    try:
        start, end = int(span[0]), int(span[1])
    except (TypeError, ValueError):
        return original
    lines = original.split("\n")
    if start < 0 or end >= len(lines) or start > end:
        return original
    return "\n".join(lines[:start] + lines[end + 1:])


def shared_introductions(unit) -> frozenset[str]:
    """The tokens both sides' ADDED lines introduce: in each side's
    additions, and in neither the base nor the file outside the conflict
    block. Pure; never raises (a unit without its sides yields nothing)."""
    try:
        return extract_obligations(unit).shared
    except Exception:  # noqa: BLE001 — the fact is advisory
        return frozenset()


def _shared_introductions(unit, base: str, added_cur, added_rep) -> frozenset[str]:
    """The derivation, on the obligations' own scoped base and added lines.
    The candidates are the small sets (the added lines, masked); whether a
    candidate is already known is asked of the base and the rest of the file
    as they stand — a candidate that appears there only inside a comment or
    a string reads as known, which withholds a fact and never invents one."""
    try:
        lang = getattr(unit, "language", None)
        cand = (_tokens("\n".join(added_cur or ()), lang)
                & _tokens("\n".join(added_rep or ()), lang))
        if not cand:
            return frozenset()
        texts = [base or "", _text(unit, "base"), _outside_the_block(unit)]
        shared = set()
        for tok in cand:
            rx = re.compile(r"(?<![\w.])" + re.escape(tok) + r"(?![\w.])")
            if not any(rx.search(x or "") for x in texts):
                shared.add(tok)
        return frozenset(shared)
    except Exception:  # noqa: BLE001 — never raises
        return frozenset()


def _base_far_exceeds_sides(base: str, current: str,
                            replayed: str) -> bool:
    """RR38-32's scope test: the shared whole-file base_side against
    hunk-interior sides is the garbage shape; a base at the sides'
    own scale is the legitimate whole-region conflict. The 4x+8
    constant absorbs small fully-conflicted files (calibrated on the
    finding's own 300-line-base/3-line-hunk probe: 300 > 4·1+8)."""
    nbase = len(base.splitlines())
    nside = max(len((current or "").splitlines()),
                len((replayed or "").splitlines()))
    return nbase > 4 * nside + 8


def _added_only(base: str, side: str) -> SideObligations:
    """RR38-32's region-scoped decline: keep only the ADDED leg (a
    side line absent from the whole base is genuinely added at any
    scope); the removed/changed legs need a same-scope base."""
    base_set = {ln.strip() for ln in base.splitlines() if ln.strip()}
    added = [ln for ln in side.splitlines()
             if ln.strip() and ln.strip() not in base_set]
    return SideObligations(added=added, changed=[], removed=[])


def _side_obligations(base: str, side: str) -> SideObligations:
    """What ``side`` did to ``base``, as added/changed/removed line content.

    Walks histogram-diff (:func:`capybase.diff.line_matcher`) opcodes on the line lists:
    - ``insert`` → ``added`` (the side's new lines).
    - ``delete`` → ``removed`` (base lines the side dropped).
    - ``replace`` → ``changed`` (paired old/new lines). A multi-line replace is
      split into per-line pairs (zip), with any excess lines routed to
      ``added`` (side longer) or ``removed`` (base longer) — so nothing is lost.
    """
    base_lines = base.splitlines()
    side_lines = side.splitlines()
    if base_lines == side_lines:
        return SideObligations()  # unchanged side — nothing to preserve

    added: list[str] = []
    changed: list[tuple[str, str]] = []
    removed: list[str] = []

    matcher = line_matcher(base_lines, side_lines)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            added.extend(side_lines[j1:j2])
        elif tag == "delete":
            removed.extend(base_lines[i1:i2])
        elif tag == "replace":
            old = base_lines[i1:i2]
            new = side_lines[j1:j2]
            # Pair up the replaced lines; route the unpaired tail to the right
            # bucket so a length-changing replace still records every line.
            for o, n in zip(old, new):
                changed.append((o, n))
            if len(new) > len(old):
                added.extend(new[len(old):])
            elif len(old) > len(new):
                removed.extend(old[len(new):])
    return SideObligations(added=added, changed=changed, removed=removed)


def obligations_satisfied(
    obligations: Obligations, resolved: str
) -> tuple[bool, list[str]]:
    """Whether ``resolved`` preserves both sides' load-bearing obligations.

    A side's ``added`` and ``changed`` content must appear in the resolution.
    ``removed`` (a deliberate deletion) is HONORED, not required — flagging a
    clean deletion as "missing" would conflict with the modify/delete machinery.
    Returns ``(satisfied, dropped)`` where ``dropped`` lists the specific
    obligations the resolution failed to carry (for the validator's message and
    the review bundle). Empty obligations impose no requirement.
    """
    # RR27-11: None reads as no lines (the never-raise posture of
    # the extraction door above)
    resolved_lines = (resolved or "").splitlines()
    present = {ln.strip() for ln in resolved_lines if ln.strip()}
    dropped: list[str] = []

    # S31-A4 (the S30-146-era review, decided): LINE NOISE is never a
    # load-bearing obligation. A side whose diff adds only punctuation/
    # brace lines (`}`, `);`, blanks) records them as obligations, and a
    # restructured resolution that places its braces differently then
    # trips the strict-mode veto on "dropped a side obligation" — noise
    # presented as load-bearing. A line with NO identifier character
    # carries no obligation; the counts stay visible in the prompt block
    # (telemetry), only the satisfied-check excludes them.
    import re as _re_noise
    # RR38-31: the ident class is \w (Unicode-aware) — the ASCII set
    # classified every all-non-ASCII line (CJK comments, CJK
    # identifiers) as noise, silently unenforced by this default-on
    # gate; punctuation/brace noise stays exempt in every language
    # (punctuation is not \w).
    _has_ident = _re_noise.compile(r"\w")

    # The tokens both sides introduce. An added line kept with one of them
    # changed is the line, not a drop of it: the same tokens in the same
    # order, a shared one read as "some value". Two additions that chose the
    # same number, and a resolution that re-assigned one, is the shape; a
    # line changed anywhere else, or gone, is read exactly as before.
    shared = frozenset(getattr(obligations, "shared", None) or ())
    _any_shared = _sequences = None
    if shared:
        _any_shared = re.compile(
            "|".join(re.escape(t) for t in sorted(shared)))
        _lang = getattr(obligations, "language", None)
        _sequences = [tuple(_token_list(ln, _lang)) for ln in present]
    for label, side in (("CURRENT", obligations.current), ("REPLAYED", obligations.replayed)):
        # ADDED content: a whole new line the side introduced must appear in the
        # resolution (a relocated-but-present line still satisfies it).
        for ln in side.added:
            if (ln.strip() and ln.strip() not in present
                    and _has_ident.search(ln)):
                if (_sequences is not None and _any_shared.search(ln)
                        and _kept_with_a_shared_token_changed(
                            tuple((tok,) if tok in shared else tok
                                  for tok in _token_list(ln, _lang)),
                            _sequences)):
                    continue
                dropped.append(f"{label} added: {_trunc(ln)}")
        # CHANGED content: a base line the side edited must NOT still be the old
        # base line in the resolution (that would mean the edit was silently
        # reverted). We do NOT require the side's exact new line to appear —
        # when BOTH sides changed the same base line, the correct resolution is a
        # synthesis of both edits (neither side's exact line), and that synthesis
        # is correct as long as it didn't revert to base. This catches the
        # failure mode the token-set heuristics miss (a modification reverted)
        # without penalizing a valid combined merge. A pair where NEITHER
        # side carries an identifier is the same line-noise class.
        for old, new in side.changed:
            # RR20-70: a MULTI-LINE replacement can never be found in
            # the single-line `present` set — the not-reverted leg was
            # permanently True for it, so a common base line ("return 0;")
            # duplicated anywhere else in the file false-flagged the
            # faithful resolution as a revert. ANY line of the new
            # content present anywhere satisfies the leg (single-line
            # pairs reduce to the previous exact-line test unchanged).
            new_tokens = {ln.strip() for ln in new.splitlines() if ln.strip()}
            new_satisfied = any(tok in present for tok in new_tokens)
            if (old.strip() and old.strip() in present
                    and not new_satisfied
                    and (_has_ident.search(old) or _has_ident.search(new))):
                dropped.append(f"{label} changed (reverted to base): {_trunc(old)} -> {_trunc(new)}")

    return (not dropped, dropped)


def render_obligation_block(obligations: Obligations) -> str:
    """A "must preserve" prompt block for the obligations, or '' if empty.

    Emits one section per non-empty side, each listing its obligations. Returns
    an empty string when both sides are empty (an unchanged/identical conflict)
    so the caller omits the block entirely. Designed to drop into the resolve
    prompt's ``sides_text`` (budget-protected, never trimmed).
    """
    # D7b (s27): cap the LISTING at max_per_side — the obligations are a
    # file-wide three-way diff, so a tiny conflict in a heavily-changed file
    # (protobuf-0001: a 2-line region carrying ~400 file-wide additions)
    # blew the prompt to 33K chars and the model returned empty every
    # round. The VALIDATOR (obligations_satisfied) still checks every
    # obligation; only the prompt listing is capped, with the count stated
    # so the model knows more exist and the side bodies are authoritative.
    max_per_side = 25
    lines: list[str] = []
    if not obligations.current.empty:
        lines.append(f"{SIDE_LABEL_CURRENT_UPSTREAM} must preserve:")
        _cl = obligations.current.summary_lines()
        lines.extend(f"  - {x}" for x in _cl[:max_per_side])
        if len(_cl) > max_per_side:
            lines.append(
                f"  …and {len(_cl) - max_per_side} more (the side body below "
                f"is authoritative — preserve its intent)")
    if not obligations.replayed.empty:
        lines.append(f"{SIDE_LABEL_REPLAYED} must preserve:")
        _rl = obligations.replayed.summary_lines()
        lines.extend(f"  - {x}" for x in _rl[:max_per_side])
        if len(_rl) > max_per_side:
            lines.append(
                f"  …and {len(_rl) - max_per_side} more (the side body below "
                f"is authoritative — preserve its intent)")
    if not lines:
        return ""
    return "Side obligations (the load-bearing changes — preserve each):\n" + "\n".join(lines) + "\n\n"


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?")


def _kept_with_a_shared_token_changed(wanted: tuple, sequences: list) -> bool:
    """Whether some line of the resolution carries the added line with one of
    the tokens both sides introduce replaced. ``wanted`` is the added line's
    token sequence with each shared token as a one-tuple; a line of the
    resolution matches it when every other token is the same, in the same
    order, and a token of the SAME KIND stands where a shared one was — a
    number for a number, a name for a name. So a line that is gone is a
    drop, and so is one changed anywhere else."""
    if not any(isinstance(w, tuple) for w in wanted):
        return False  # the added line shares nothing: the exact-line law is its own
    for seq in sequences:
        if len(seq) != len(wanted):
            continue
        for w, got in zip(wanted, seq):
            if isinstance(w, tuple):
                if bool(_NUMBER_RE.fullmatch(w[0])) != bool(_NUMBER_RE.fullmatch(got)):
                    break
            elif w != got:
                break
        else:
            return True
    return False


def _text(unit: "object", side: str) -> str:
    side_obj = getattr(unit, side, None)
    return getattr(side_obj, "text", "") or ""


def _trunc(line: str, limit: int = 60) -> str:
    """A single-line, length-capped rendering of an obligation line."""
    s = " ".join((line or "").split())  # collapse internal whitespace/newlines
    if len(s) > limit:
        return s[: limit - 1] + "…"
    return s
