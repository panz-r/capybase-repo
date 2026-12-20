"""M10-10 (S29-355's registration): POST-SESSION CONTRIBUTION
LABELS — unique_contribution / marginal_contribution /
redundant / no_effect / unknown, derived from the journals'
own evidence (the attempts, the acceptances, the session's
final result), NEVER GUESSED where the counterfactual is
unknowable (the no-guess law: an escalated session's "would
another mechanism have saved it?" is not answerable offline
— those attempts are unknown, not laundered into a claim).

THE RULES (v1, all derivable today):
- unique_contribution: the attempt SOLVED its unit and its
  mechanism IS the unit's final acceptance (the last
  candidate_accepted's via) in a COMPLETED session — it
  actually mattered, not merely "ran in a successful case";
- no_effect: the attempt produced nothing that was used — a
  decline, or a solve whose candidate a later mechanism
  superseded (the unit's final via differs);
- unknown: every attempt in an ESCALATED session (the
  counterfactual is unknowable offline);
- marginal_contribution / redundant: RESERVED as a pair
  until M10-13's counterfactual shadows arrived — REDUNDANT
  is now DERIVED (a solved-and-final attempt whose unit's
  counterfactual_shadow shows a whitelisted alternative
  WOULD_HAVE_SOLVED the same acceptance — equivalent-
  sufficient, at least one of the pair is redundant);
  MARGINAL stays reserved: whether a DIFFERING proposal
  would have passed validation is unknowable without
  shadow-running the validators, which the whitelist forbids.
  Asserting either from schedule alone would be the guess the
  registration forbids.
"""

from __future__ import annotations

from pathlib import Path

UNIQUE = "unique_contribution"
MARGINAL = "marginal_contribution"
REDUNDANT = "redundant"
NO_EFFECT = "no_effect"
UNKNOWN = "unknown"


#: THE ACCEPT-VIA ALIASES (S29-375b, the review's live probe):
#: two mechanisms EMIT their acceptances under SHORTER via
#: spellings than their attempt names — candidate_accepted
#: says "structural"/"sbcr" while the attempt (and the
#: counterfactual event's via) says "structural_resolve"/
#: "combination_search". With exact matching, every such
#: solve labeled NO_EFFECT (the structural probe: solved ->
#: no_effect — the learner never saw their contributions)
#: and their counterfactual covers were unreachable. The
#: fold normalizes through this ONE map; the payloads
#: themselves stay unchanged (their spellings are
#: user-visible journal vocabulary).
_ACCEPT_VIA_ALIASES = {
    "structural": "structural_resolve",
    "sbcr": "combination_search",
}


def _norm_via(via: str) -> str:
    return _ACCEPT_VIA_ALIASES.get(via, via)


def _via_matches(via: str, mechanism: str) -> bool:
    """The unit's final acceptance's via names the mechanism —
    exact (after the accept-via aliases), OR the LLM family
    (the model path records under plain_llm /
    history_augmented_llm / ... — the S29-356 find, applied
    here before it laundered every model solve into
    no_effect)."""
    if _norm_via(via) == mechanism:
        return True
    return mechanism == "llm" and "llm" in via


def _via_family_matches(a: str, b: str) -> bool:
    """Two via labels name the same contributor — exact (after
    the accept-via aliases), or both members of the LLM
    family (plain_llm / history_augmented_llm / ...; the
    counterfactual event's via records the task label
    verbatim)."""
    if _norm_via(a) == _norm_via(b):
        return True
    return "llm" in a and "llm" in b


def label_attempts(attempts: list[dict], acceptances: list[dict],
                   final_result: str,
                   counterfactuals: "list[dict] | None" = None) \
        -> list[dict]:
    """Label one session's attempt rows. ``acceptances`` are
    the session's candidate_accepted payloads (in order);
    the unit's FINAL contributor is its last acceptance's
    ``via`` (a later acceptance supersedes earlier ones).
    ``counterfactuals`` are the session's counterfactual_shadow
    payloads (M10-13) — a solved-and-final attempt whose unit
    shows a whitelisted alternative WOULD_HAVE_SOLVED is
    REDUNDANT (equivalent-sufficient), not unique."""
    if final_result in ("escalated", "unknown"):
        # the no-guess law: the counterfactual is unknowable — for an
        # escalated session by design, for a TORN one (crashed before
        # completion) because the session's own outcome was never
        # established; either way the attempts are unknown, never
        # laundered into a claim (RR26-20: the fold guarded this at
        # its own call site, the function's door now enforces it too)
        return [{**a, "contribution": UNKNOWN}
                for a in attempts]
    final_via: dict[str, str] = {}
    for acc in acceptances:          # in journal order — the
        # LAST acceptance per unit wins (supersession)
        via = str(acc.get("via") or "")
        # RR26-20: index under EVERY identity the acceptance carries —
        # unit_id AND path. The old single `unit_id or path` key
        # desynced against an attempt keyed the other way (acceptance
        # path-only, attempt uid-carrying) and a genuine solve labeled
        # no_effect — the learner's effectiveness scores read the miss.
        if not via:
            continue
        for k in (str(acc.get("unit_id") or ""),
                  str(acc.get("path") or "")):
            if k:
                final_via[k] = via
    # per unit: did a whitelisted alternative provably cover
    # an acceptance? Only events whose via names the unit's
    # FINAL contributor count (a superseded acceptance's
    # counterfactual describes a text a later mechanism
    # replaced — honest data about that moment, not about
    # the final answer). RR42-08: the via match happens at the
    # ATTEMPT, against its final via resolved through EVERY
    # identity (RR26-20's law, the cover's third leg) — matching
    # against final_via[cf key] alone dropped a unit-id-only
    # counterfactual whose acceptance carried only the path, and
    # minted UNIQUE where this module's own doctrine says REDUNDANT.
    cf_events: dict[str, list[tuple[str, bool]]] = {}
    for cf in counterfactuals or []:
        key = str(cf.get("unit_id") or cf.get("path") or "")
        if not key:
            continue
        cf_events.setdefault(key, []).append((
            str(cf.get("via") or ""),
            any(isinstance(alt, dict) and alt.get(
                "proposal_outcome") == "would_have_solved"
                for alt in cf.get("alternatives") or [])))

    def _cover(key: str, m_via: str) -> bool:
        # LAST via-matching event per unit wins (journal order) — a
        # repair re-acceptance supersedes the earlier text, and a
        # cover of a SUPERSEDED acceptance is not a cover of the
        # final answer (the review's live probe: the stale first
        # cover laundered REDUNDANT onto a differs-only final)
        hits = [flag for via, flag in cf_events.get(key, ())
                if _via_family_matches(via, m_via)]
        return bool(hits[-1]) if hits else False
    labeled = []
    for a in attempts:
        # RR26-20: resolve through EVERY identity the attempt carries
        # (uid first, path second) — the mirror of the acceptance-side
        # indexing above
        uid = str(a.get("unit_id") or "")
        pth = str(a.get("path") or "")
        m_via = final_via.get(uid, "") or final_via.get(pth, "") or ""
        cov_flag = ((bool(uid) and _cover(uid, m_via))
                    or (bool(pth) and _cover(pth, m_via)))
        if a.get("outcome") == "solved" and _via_matches(
                m_via, a.get("mechanism")):
            labeled.append({**a, "contribution": (
                REDUNDANT if cov_flag
                else UNIQUE)})
        elif a.get("outcome") == "solved" and not m_via:
            # RR42-07 (RF-874): a solve whose unit has NO acceptance
            # leg at all (a torn tail, an acceptance the fold could
            # not read) — absence is not evidence of no effect; the
            # labeling layer abstains instead of minting NO_EFFECT
            labeled.append({**a, "contribution": UNKNOWN})
        else:
            # a decline produced nothing used; a solve whose
            # unit's final acceptance names another mechanism
            # was superseded — either way, no effect
            labeled.append({**a, "contribution": NO_EFFECT})
    return labeled


def fold_contributions(roots) -> dict:
    """Scan journals; label every mechanism_attempt; return
    {rows, unreadable, sessions} (the tolerant-reader
    doctrine)."""
    rows: list = []
    unreadable = 0
    seen_dirs: set = set()
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root / "journal.jsonl"]
        elif root.is_file() and root.name == "journal.jsonl":
            # the scan's own law: roots are journal files or
            # directories — a file root is its own journal
            candidates = [root]
        else:
            from capybase.routing_dataset import safe_mtime
            candidates = sorted(
                root.glob("**/journal.jsonl"),
                key=safe_mtime, reverse=True)
        for journal in candidates:
            if not journal.is_file():
                continue
            if journal.parent in seen_dirs:
                continue
            try:
                # RR17-28's law, as the cost fold keys it: the
                # RESOLVED directory — a session reached through
                # a symlink alias or a '..'-spelled root is ONE
                # journal to this scan, not one per spelling
                session_dir = journal.parent.resolve()
            except OSError:
                continue
            if session_dir in seen_dirs:
                continue
            seen_dirs.add(session_dir)
            # the session's RESOLVED directory stands in for an id-less
            # event, keyed exactly as the routing fold keys its
            # rows (the join's two halves must carry ONE
            # identity, or every label here is a dead row)
            fallback_sid = str(session_dir)
            attempts, acceptances = [], []
            counterfactuals = []
            events = []
            # RR23-14: refused/vanished reads count unreadable
            # (the tolerant-reader doctrine this fold names), never
            # crash the label pass. RR42-07: the PHYSICAL line grid
            # (journal_lines, RF-844) — splitlines() tore an event at
            # a raw U+2028 into two non-JSON fragments, and the
            # mechanism vanished from every waste_ratio denominator.
            from capybase.journal import iter_journal_events, journal_lines
            if journal_lines(journal) is None:
                unreadable += 1
                continue
            # THE canonical reader's projection, as the routing fold
            # reads it: this loop's own json.loads caught one exception
            # and spread a truthy non-dict payload, so one torn line
            # took the fold — and the snapshot and reports above it —
            # down. One reader decides what a journal line is; its
            # count is the lines that parsed to nothing.
            _rows, _bad = iter_journal_events(
                journal, with_seq=True, count_unreadable=True)
            unreadable += _bad
            events = [raw for _sid, _seq, _et, _p, raw in _rows]
            for ev in events:
                et = ev.get("event_type", "")
                if et == "mechanism_attempt":
                    p = ev.get("payload") or {}
                    attempts.append({**p,
                                     "seq": ev.get("seq"),
                                     "step": ev.get("step_index"),
                                     "session_id": ev.get(
                                         "session_id")
                                     or fallback_sid,
                                     "unit_id": ev.get("unit_id"),
                                     "path": ev.get("path")})
                elif et == "counterfactual_shadow":
                    counterfactuals.append({
                        **(ev.get("payload") or {}),
                        "unit_id": ev.get("unit_id"),
                        "path": ev.get("path")})
                elif et == "candidate_accepted":
                    # THE REVIEW'S FIND: real acceptance payloads
                    # carry NO unit_id/path (they ride the event's
                    # top level) — passing the bare payload keyed
                    # every unit on "" and NOTHING ever labeled
                    # unique from real journals (the pins passed
                    # only via hand-built dicts)
                    acceptances.append({
                        **(ev.get("payload") or {}),
                        "unit_id": ev.get("unit_id"),
                        "path": ev.get("path")})
            # the session's final result is routing_dataset's
            # derivation (_final_result), not a re-spelling beside it
            from capybase.routing_dataset import _final_result
            final = _final_result(events)
            if final == "unknown":
                # a torn journal's counterfactual is also
                # unknowable — unknown, never laundered
                rows.extend({**a, "contribution": UNKNOWN}
                            for a in attempts)
            else:
                rows.extend(label_attempts(
                    attempts, acceptances, final,
                    counterfactuals=counterfactuals))
    return {"rows": rows, "unreadable": unreadable,
            "sessions": len(seen_dirs)}
