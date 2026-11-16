"""M10-13 (S29-355's registration): CHEAP COUNTERFACTUAL
SHADOW EXECUTION (evaluation mode) — when a mechanism accepts
a unit's resolution, run the eligible CHEAP DETERMINISTIC
alternatives' PURE PROPOSERS against the same texts and
journal what each WOULD HAVE PROPOSED. Never affects the real
candidate: the proposers are pure text computations (no unit
mutation, no repo writes, no validation), so the
"transactional rollback" is by CONSTRUCTION — there is
nothing to roll back, and the pins prove it both at the
module level and end to end.

THE WHITELIST (small, by design): only mechanisms whose
proposal seam is a PURE function in its own module —
docs_union and list_union. The orchestrator's _try_*
wrappers are NOT called (they run the validation gauntlet —
the expensive validators the registration forbids
shadow-running). empty_side_fragment, combination_search and
source_portfolio have no pure proposer seam yet; recorded,
not silently omitted.

THE CLASSIFICATION (proposal-level, honest about what a pure
proposal can know):
- would_have_solved: the proposal is BYTE-IDENTICAL to the
  text the pipeline actually ACCEPTED (and that acceptance
  passed the full gauntlet) — B would have produced the same
  answer through the same validation;
- differs: the proposal changes the text but is not the
  accepted answer — whether it would PASS validation is
  unknowable without running validators (the whitelist
  forbids it), so it is never laundered into "solved";
- no_change: the proposal is the base text (nothing new);
- declined: the proposer declined, with its reason.

THE "SOMETIMES" (v1): every acceptance while enabled — the
whitelist bounds the work (two pure text calls). M10-14
replaces always with uncertainty-driven selection.

THE ELIGIBILITY DOCTRINE (deliberate): no config-eligibility
guard on the shadowed alternatives. M10-12's
never-ineligible law governs RUNTIME proposals (never
propose RUNNING what is configured off); this is evaluation
data from pure functions, and the actionable row is exactly
"the config-off deterministic would have covered this
acceptance" — the enable-it evidence. The whitelist is the
safety boundary.

COVERAGE (v3, RF-957: the cascade emitters record through
_record_resolution_attempt now, so the RECORDER's accept seam
emits every shadow — docs/list union, empty_side,
generated_file_side, the model family, sbcr, structural,
test_gated_side, ordered_splice, block_capture — and the six
former inline one-line calls are gone (they double-emitted
once the records landed; the via labels ride the mechanism
taxonomy: 'sbcr'/'structural', not the legacy
'combination_search'/'structural_resolve' spellings). Manual
mode keeps its own call (S29-375 — the first note's
enumeration was INCOMPLETE:
the sweep found test_gated_side/ordered_splice/block_capture
in neither list, and the 'reuse tiers' claim was WRONG —
they have no accept-emit site at all; they resolve through
recorded outcomes or decline). The remaining OUTSIDE
surfaces, recorded: the whole-file swap reconciliation emit
in _resolve_step (a RE-ATTRIBUTION emit, not a fresh accept)
and R3 best-of-n (harvest-only) — extending to either is the
same one-line pattern, recorded here so the learner's
coverage is never overread.

THE PATH-DISJOINTNESS FACT: docs_union and list_union gate
on disjoint path classes, so B-is-the-other-union
would_have_solved never fires on real paths; the live
witness class is a MODEL acceptance exactly equal to a
(config-off) proposer's output — the cost signal.
"""

from __future__ import annotations

import hashlib

WOULD_HAVE_SOLVED = "would_have_solved"
DIFFERS = "differs"
NO_CHANGE = "no_change"
DECLINED = "declined"

#: the small whitelist: mechanism name -> pure proposer.
#: Every entry MUST be a pure function
#: (path, base, current, replayed) -> result with .text/.reason.
PROPOSERS = {}


def _register():
    from capybase.docs_union import propose_docs_union
    from capybase.list_union import propose_list_union
    PROPOSERS["docs_union"] = propose_docs_union
    PROPOSERS["list_union"] = propose_list_union


_register()


def _strip_one_nl(t: "str | None") -> "str | None":
    """Remove at most ONE trailing newline (the splice-
    coordinate artifact: marker-block units carry side texts
    without trailing newlines, so a proposer's rejoin lacks
    the newline a whole-block answer carries — the debug
    loop's one-character find). ONE, never all: a blank-line
    difference stays a difference."""
    if t is None:
        return None
    return t[:-1] if t.endswith("\n") else t


def _eq(a: "str | None", b: "str | None") -> bool:
    return a == b or _strip_one_nl(a) == _strip_one_nl(b)


def classify_proposal(proposed: "str | None", *,
                      accepted_text: "str | None",
                      base_text: "str | None") -> str:
    """The proposal-level outcome vocabulary."""
    if proposed is None:
        return DECLINED
    # RR25-03: a proposal that is BYTE-EXACT the accepted text is a
    # solve even when _eq would also call it base-equal — the single-
    # newline tolerance exists to forgive SPLICE-COORDINATE artifacts,
    # not to erase a genuine one-newline resolution act (accepted
    # "x\n" vs base "x"): the byte-exact-accept check gates the
    # tolerance, which may then fire only on proposals the acceptance
    # did NOT choose (the revert class below).
    if proposed == base_text or (accepted_text != proposed
                                 and _eq(proposed, base_text)):
        # NO_CHANGE outranks WOULD_HAVE_SOLVED: on a conflict the human
        # resolved by REVERTING to base (accepted == base), a proposal of
        # base matches the accepted text only because doing nothing
        # coincided with the revert — crediting it would let a mechanism
        # that unconditionally returns base harvest solver credit on
        # exactly that class. Credit requires a resolution act (a text
        # that differs from base and matches the accepted outcome).
        return NO_CHANGE
    if _eq(proposed, accepted_text):
        return WOULD_HAVE_SOLVED
    return DIFFERS


def union_hunk_base(base: str, current: str, replayed: str,
                    refined_base: "str | None" = None) -> str:
    """RF-758/RR38-28: the ONE hunk-base extractor, shared by the
    shadow's unit_texts and the orchestrator's _try_* wrappers (the
    old shadow extraction implemented tiers 1 and 3 only, so every
    unrefined unit was judged against the WHOLE file while the
    accepted candidate was produced against the hunk base — the
    shadow's core datum systematically inverted in exactly the class
    RR-N-36's tier-2 recovery exists for).

    Precedence: the recorded ``diff3_refined`` base; else the
    SEQUENCE-ALIGNMENT recovery — the whole-file region where BOTH
    sides' LONGEST alignment agrees (their shared context anchor; a
    duplicate line elsewhere is a shorter coincidental match, not
    the anchor), "" when neither side shares any context (a pure
    both-add hunk); else the whole-base text (the conservative
    status quo). NOTE: the ``_base_hunk_via_diff3`` idiom does NOT
    fit here — diff3(whole, hunk_cur, hunk_rep) returns the file's
    OUT-of-hunk lines as the block base, the opposite region."""
    if refined_base is not None:
        return refined_base
    # RR57-31: keepends — the recovered hunk base keeps its own line
    # terminators (CRLF anchors stopped matching CRLF buffers under
    # the splitlines+"\n"-join byte-drift).
    bl, cl, rl = (base.splitlines(keepends=True),
                  current.splitlines(keepends=True),
                  replayed.splitlines(keepends=True))

    def _equal_regions(side: list) -> list:
        import difflib
        sm = difflib.SequenceMatcher(None, bl, side, autojunk=False)
        return [(i1, i2) for tag, i1, i2, _j1, _j2
                in sm.get_opcodes() if tag == "equal"]

    rc, rr = _equal_regions(cl), _equal_regions(rl)
    if not rc and not rr:
        return ""      # a pure both-add hunk: no base context
    _lc = max(rc, key=lambda r: r[1] - r[0], default=None)
    _lr = max(rr, key=lambda r: r[1] - r[0], default=None)
    if _lc is not None and _lc == _lr:
        return "".join(bl[_lc[0]:_lc[1]])
    return base        # ambiguous: the conservative status quo


def unit_texts(unit) -> "tuple[str, str, str]":
    """The (base, current, replayed) texts, mirroring the _try_*
    wrappers' own extraction — ALL THREE TIERS of it (RR38-28: the
    hunk-level view when refined, the sequence-alignment recovery
    when not, the whole base only as the conservative last resort)."""
    md = getattr(unit, "structural_metadata", None) or {}
    region = md.get("diff3_refined")
    refined_base = (region or {}).get("base") \
        if isinstance(region, dict) else None
    base_text = union_hunk_base(
        getattr(unit.base, "text", None) or "",
        getattr(unit.current, "text", None) or "",
        getattr(unit.replayed, "text", None) or "",
        refined_base)
    return (base_text,
            getattr(unit.current, "text", None) or "",
            getattr(unit.replayed, "text", None) or "")


def shadow_rows(unit, *, via: str, accepted_text: "str | None",
                alternatives) -> list:
    """One row per whitelisted alternative: what B WOULD HAVE
    proposed against the same texts. PURE — reads the unit's
    texts, calls the whitelisted proposers, classifies.
    ``alternatives`` is the caller's eligible-and-not-via
    whitelist subset (the orchestrator applies the
    config-eligibility guard; this module stays pure)."""
    rows = []
    base, cur, rep = unit_texts(unit)
    path = str(getattr(unit, "path", "") or "")
    for name in alternatives:
        proposer = PROPOSERS.get(name)
        if proposer is None:
            continue
        try:
            result = proposer(path, base, cur, rep)
            proposed = getattr(result, "text", None)
            reason = getattr(result, "reason", None)
        except Exception as exc:  # noqa: BLE001 — one bad
            # proposer must never break the flow; the row
            # records the error honestly
            proposed, reason = None, \
                f"{type(exc).__name__}: {exc}"[:120]
        outcome = classify_proposal(
            proposed, accepted_text=accepted_text,
            base_text=base)
        row = {"mechanism": name,
               "proposal_outcome": outcome}
        if outcome in (WOULD_HAVE_SOLVED, NO_CHANGE) \
                and proposed != (
                        accepted_text if outcome ==
                        WOULD_HAVE_SOLVED else base):
            # equality held only across the one-newline
            # normalization — named, never silent
            row["normalized_newline"] = True
        if reason is not None:
            row["reason"] = str(reason)
        if proposed is not None:
            row["proposal_digest"] = hashlib.sha256(
                proposed.encode("utf-8",
                                errors="replace")).hexdigest()[:16]
        rows.append(row)
    return rows


def _observation_count(snapshot: "dict | None",
                       mechanism: str) -> int:
    """The mechanism's observation count from v1's snapshot
    (0 when unknown — unknown = maximal uncertainty, the
    count IS the uncertainty signal; the Beta posterior's
    width is monotone in n for a fixed rate, so the
    count-ascending rank is the uncertainty-descending rank)."""
    if not snapshot:
        return 0
    e = (snapshot.get("mechanisms") or {}).get(mechanism)
    if not isinstance(e, dict):
        return 0
    try:
        return int(e.get("n") or 0)
    except (TypeError, ValueError):
        return 0


def select_alternatives(candidates, *, snapshot=None,
                        max_per_acceptance=None,
                        session_cap=None, rows_used=0):
    """M10-14: WHICH whitelisted alternatives to shadow —
    the POORLY MEASURED first (v1's observation counts,
    ascending; ties keep the whitelist order — deterministic
    by construction). ``max_per_acceptance`` bounds the slots
    per acceptance; ``session_cap``/``rows_used`` are the
    HARD cost cap (spent -> nothing is shadowed, regardless
    of uncertainty). Returns (kept, not_shadowed, ranked):
    the not-shadowed carry their reason; the ranked list
    rides the journal so the selection is re-derivable."""
    ranked = sorted(
        candidates,
        key=lambda m: _observation_count(snapshot, m))
    ranked_info = [
        {"mechanism": m,
         "n": _observation_count(snapshot, m)} for m in ranked]
    remaining_cap = (None if session_cap is None
                     else max(0, session_cap - rows_used))
    if remaining_cap == 0:
        return [], [{"mechanism": m,
                     "reason": "session_cap",
                     "n": _observation_count(snapshot, m)}
                    for m in ranked], ranked_info
    slot_bound = (len(ranked) if max_per_acceptance is None
                  else max(0, int(max_per_acceptance)))
    slots = slot_bound
    if remaining_cap is not None:
        slots = min(slots, remaining_cap)
    kept = ranked[:slots]
    # the BINDING bound names the reason: the cap only when it
    # is the tighter of the two (both active: cap < slots ->
    # session_cap; else the slot limit)
    binding = ("session_cap"
               if remaining_cap is not None
               and remaining_cap < slot_bound else "slot_limit")
    not_shadowed = [
        {"mechanism": m, "reason": binding,
         "n": _observation_count(snapshot, m)}
        for m in ranked[slots:]]
    return kept, not_shadowed, ranked_info
