"""M9 / SA22 (S29-313h's registration — the RP15 pattern applied
to the semantic gate): THE ENFORCEMENT-FLIP CONSIDERATION. Should
the semantic gate ENFORCE — reject a candidate carrying a
counterexample — instead of staying shadow, and at which ladder
levels would the enforcement bind? The answer is a RECORDED
DECISION, never a presumption: the consideration is GATED on
SA17's shadow evidence — the silent-wrong-merge rate must be KNOWN
over a real corpus before the question even has an answer, and
nothing here enables anything (the enforcement code does not
exist and is not built in this module; a later flip consumes the
record, never the presumption).

THE TWO BARS:
- THE CORPUS BAR (default 30 shadowed flows): the rate must be
  known over a corpus, not an anecdote (the Tier-A doctrine —
  the bar is parameterizable and the bar USED rides the record,
  so a later reader re-derives the decision).
- THE RATE BAR (default strictly above 0.0): enforcement BLOCKS
  merges, so it must be EARNING its blockage. A gate that never
  disagreed with the pipeline over a real corpus has demonstrated
  no benefit — the honest decision there is SHADOW-ONLY (keep
  measuring), because zero demonstrated catch does not pay for
  the false-block risk enforcement adds. A gate that DID catch
  silent wrong merges at a measured rate above the bar has earned
  the flip's consideration.

THREE OUTCOMES, THREE MEANINGS (not "two outcomes + a default"):
- NOT NOW — the evidence is not there (nothing shadowed / not a
  corpus). A deferral, not a policy: the question cannot be
  answered yet.
- SHADOW-ONLY — the evidence IS there and says don't enforce.
- ENFORCE — the evidence IS there and says the flip may bind, ON
  THE RUNGS THE CATCHING EVIDENCE EXERCISED: the union of the
  silent-wrong-merge walks' levels_run. A rung with zero measured
  catches has earned no enforcement; binding it would be
  presumption the shadow never measured.
"""

from __future__ import annotations

import json
from dataclasses import replace
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from capybase.semantic_shadow import ShadowVerdict, dedup_verdicts

#: a corpus, not an anecdote (the Tier-A doctrine; a real harvest
#: raises it, a smoke corpus lowers it — the record carries the
#: bar used)
MIN_SHADOWED = 30
#: enforcement must be earning its blockage — the gate must have
#: caught silent wrong merges at a rate STRICTLY above the bar
RATE_BAR = 0.0

ENFORCE = "enforce"
SHADOW_ONLY = "shadow_only"
NOT_NOW = "not_now"


@dataclass(frozen=True)
class EnforcementDecision:
    """One recorded consideration. The inputs ride verbatim — a
    later reader re-derives the verdict from the record alone."""

    decision: str                  # enforce | shadow_only | not_now
    shadowed: int                  # the deduped corpus size
    silent_wrong_merge: int        # the catches (the flip's case)
    would_reject: int              # everything the gate would block
    swm_rate: "float | None"       # None only when nothing shadowed
    unreadable: int                # garbled shadow rows — named,
                                   # never silently dropped, never
                                   # counted toward the corpus
    min_shadowed: int
    rate_bar: float
    enforcement_levels: tuple[int, ...]  # the rungs the catching
                                         # evidence exercised
    rationale: tuple[str, ...] = ()
    decided_at: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["rationale"] = list(self.rationale)
        d["enforcement_levels"] = list(self.enforcement_levels)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "EnforcementDecision | None":
        from capybase.numeric import finite_float   # RR35-39
        if not isinstance(d, dict) or d.get("decision") not in (
                ENFORCE, SHADOW_ONLY, NOT_NOW):
            return None
        try:
            levels = tuple(int(x) for x in
                           (d.get("enforcement_levels") or ()))
            shadowed = int(d.get("shadowed") or 0)
            _ms = int(d.get("min_shadowed") or MIN_SHADOWED)
            if _ms <= 0:
                _ms = MIN_SHADOWED
            # the record's load-bearing consistency: an ENFORCE
            # names the rungs it earned, and ONLY an enforce does
            if d["decision"] == ENFORCE and not levels:
                return None
            if d["decision"] != ENFORCE and levels:
                return None
            if list(levels) != sorted(levels):
                return None
            rate = d.get("swm_rate")
            return cls(
                decision=str(d["decision"]),
                shadowed=shadowed,
                silent_wrong_merge=int(
                    d.get("silent_wrong_merge") or 0),
                would_reject=int(d.get("would_reject") or 0),
                swm_rate=(None if rate is None else float(rate)),
                unreadable=int(d.get("unreadable") or 0),
                # RR35-39: the round-trip wall (computed above —
                # NaN is truthy, a non-positive bar equally vacuous;
                # both map to the documented default)
                min_shadowed=_ms,
                rate_bar=finite_float(
                    d.get("rate_bar"), RATE_BAR),
                enforcement_levels=levels,
                rationale=tuple(str(x) for x in
                                (d.get("rationale") or ())),
                decided_at=str(d.get("decided_at") or ""))
        except (KeyError, TypeError, ValueError):
            return None


def consider_enforcement(rows, *, min_shadowed: int = MIN_SHADOWED,
                         rate_bar: float = RATE_BAR,
                         unreadable: int = 0) -> EnforcementDecision:
    """The gated consideration over SA17's shadow rows. Every
    branch names itself — NOT NOW is the honest default, and the
    corpus is deduped by the SAME fold the summary uses (the
    journal-copies lesson: one row per (subject, witness set,
    normal decision)).

    RR35-39 (RF-722, the review pass's sibling seat): the bar
    intake wall — `rate <= nan` and `n < -3` are both False, so a
    garbage bar fell THROUGH both gates to the ENFORCE branch: the
    FLIP gate opened on a mis-typed flag (tier-a's sibling command
    shares the unvalidated float intake; the polarity here is the
    dangerous direction). Garbage bars become the documented
    defaults; the CLI names the refusal for flag values."""
    from capybase.numeric import finite_float
    rate_bar = finite_float(rate_bar, RATE_BAR)
    if rate_bar <= 0:
        rate_bar = RATE_BAR
    if not isinstance(min_shadowed, int) or isinstance(min_shadowed, bool) \
            or min_shadowed <= 0:
        min_shadowed = MIN_SHADOWED
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    deduped = dedup_verdicts(rows)
    n = len(deduped)
    if n == 0:
        return EnforcementDecision(
            NOT_NOW, 0, 0, 0, None, unreadable, min_shadowed,
            rate_bar, (),
            ("nothing has been shadowed — the semantic stage has "
             "not measured any flow, so the silent-wrong-merge "
             "rate is unknown and the gate's own answer is "
             "not now",), now)
    swm = [v for v in deduped if v.silent_wrong_merge]
    rate = len(swm) / n
    levels = tuple(sorted(
        {lv for v in swm for lv in v.levels_run}))
    rejects = sum(1 for v in deduped if v.would_reject)
    if n < min_shadowed:
        return EnforcementDecision(
            NOT_NOW, n, len(swm), rejects, rate, unreadable,
            min_shadowed, rate_bar, (),   # RR18-13: levels name the
            # rungs an ENFORCE binds on — ONLY an enforce carries
            # them (from_dict's invariant); the counts and rate
            # carry the telemetry this branch has.
            (f"the corpus is not a corpus yet: {n} shadowed "
             f"flows < the bar {min_shadowed} — a rate over an "
             f"anecdote is not evidence",), now)
    if rate <= rate_bar:
        return EnforcementDecision(
            SHADOW_ONLY, n, len(swm), rejects, rate, unreadable,
            min_shadowed, rate_bar, (),   # RR18-13: same law
            (f"over {n} shadowed flows the gate disagreed with "
             f"the pipeline {len(swm)} times (rate "
             f"{rate:.1%} <= the bar {rate_bar:.1%}) — "
             f"enforcement would add blockage risk with no "
             f"demonstrated catch; stay shadow and keep "
             f"measuring",), now)
    if not levels:
        # RR24-55: the other side of the seam: an
        # ENFORCE with no rungs round-trips to None (from_dict's
        # own invariant rejects it) — the recorded policy would
        # become unreadable and later runs read the gate as
        # undecided. Silent wrong merges whose verdicts carried no
        # exercised rungs (level-independent probes, legacy rows)
        # defer to shadow until rungs earn the binding.
        return EnforcementDecision(
            SHADOW_ONLY, n, len(swm), rejects, rate, unreadable,
            min_shadowed, rate_bar, (),
            (f"over {n} shadowed flows the gate caught "
             f"{len(swm)} silent wrong merges, but no exercised "
             f"rungs were recorded — enforcement cannot bind "
             f"without specific rungs; stay shadow and keep "
             f"measuring",), now)
    rungs = ", ".join(str(lv) for lv in levels)
    return EnforcementDecision(
        ENFORCE, n, len(swm), rejects, rate, unreadable,
        min_shadowed, rate_bar, levels,
        (f"over {n} shadowed flows the gate caught {len(swm)} "
         f"silent wrong merges (rate {rate:.1%} > the bar "
         f"{rate_bar:.1%}) — the flip may bind on "
         f"counterexamples discovered at the exercised rungs "
         f"({rungs}); deeper rungs stay shadow until they earn "
         f"evidence; the decision enables nothing by itself",),
        now)


def shadow_rows_from_roots(roots) -> "tuple[list[ShadowVerdict], int]":
    """Scan roots for retained session journals and read the
    semantic_assurance_shadow events (the SA21 wiring's payload,
    validated by SA17's strict from_dict). A garbled row — a
    corrupt line, or a shadow payload failing validation — is
    counted in the returned unreadable tally (named in the
    decision record, never silently dropped, never counted
    toward the corpus).

    THE SESSION SCOPE (the S29-315x lesson at the corpus layer,
    probed live on the first review): SA21's subject is
    step-{N} — unique WITHIN a journal, colliding ACROSS them,
    and witness ids are content-derived and collide across
    cases — so two different cases sharing a step index and a
    witness shape folded to one corpus row: both sides halved
    together, the rate hid it, and the corpus bar crossed on
    half the evidence. The row's subject is therefore namespaced
    by the event's session_id (the journal's content-stamped
    identity, already in every line): journal COPIES carry the
    same session_id and still fold (the journal-copies lesson
    preserved); different cases carry different session_ids and
    cannot fold. A line without a session_id namespaces under ""
    (tolerant — the row keeps its own subject)."""
    unreadable = 0
    rows: list = []
    seen: set = set()
    for root in roots:
        root = Path(root)
        if (root / "journal.jsonl").is_file():
            candidates = [root / "journal.jsonl"]
        else:
            # RF-766/RR38-49: the sort key STATS INSIDE A TRY — a
            # vanished/dangling journal.jsonl raised FileNotFoundError
            # in the SORT, before the loop's own vanished-file guard
            # could skip it (the tolerant-filesystem doctrine's one
            # seat whose contract is "a recorded decision, never a
            # presumption", dying as a traceback on the routine
            # scratch-cleanup race).
            def _safe_mtime(p) -> float:
                try:
                    return p.stat().st_mtime
                except OSError:
                    return 0.0

            candidates = sorted(root.glob("**/journal.jsonl"),
                                key=_safe_mtime, reverse=True)
        for journal in candidates:
            if not journal.is_file():
                # a directory (or vanished file) named
                # journal.jsonl is not a journal — the funnel's
                # own guard, mirrored
                continue
            session_dir = journal.parent
            if session_dir in seen:
                continue
            seen.add(session_dir)
            # RR31-30: project from THE canonical tolerant reader
            # (iter_journal_events, the EF-M one-reader law) — the
            # hand-rolled json.loads caught only JSONDecodeError, so
            # a deeply-nested line raising RecursionError crashed the
            # funnel where the iterator skips. The unreadable census
            # survives as a LINE count (non-empty lines the iterator
            # did not turn into events), not a second parser.
            from capybase.journal import iter_journal_events
            from capybase.semantic_shadow import SA_SHADOW_EVENT
            # RR38-33 (the census leg): the count rides the SAME
            # PHYSICAL axis as the iterator below it — splitlines
            # tore at U+2028/U+0085, so an event the iterator
            # RECOVERED still counted as unreadable (the census
            # double-named corruption the reader never saw).
            # RR38-49: the census read rides the same tolerance — a
            # journal vanishing between the is_file guard and now
            # counts unreadable, never crashes the decision command.
            try:
                _nonempty = sum(
                    1 for ln in journal.read_text(
                        encoding="utf-8", errors="replace").split("\n")
                    if ln.strip())
            except OSError:
                unreadable += 1
                continue
            _events = iter_journal_events(journal)
            unreadable += max(0, _nonempty - len(_events))
            for session, etype, payload in _events:
                if etype != SA_SHADOW_EVENT:
                    continue
                try:
                    row = ShadowVerdict.from_dict(payload or {})
                except ValueError:
                    unreadable += 1
                    continue
                if isinstance(session, str) and session:
                    # replace(), not a field-by-field rebuild —
                    # a field SA17 gains later must ride, never
                    # be silently dropped here
                    row = replace(row,
                                  subject=f"{session}/"
                                          f"{row.subject}")
                rows.append(row)
    return rows, unreadable


def consider_from_roots(roots, *,
                        min_shadowed: int = MIN_SHADOWED,
                        rate_bar: float = RATE_BAR) \
        -> EnforcementDecision:
    """The consideration over measured journals: the
    semantic_assurance_shadow events the SA21 hook emits beside
    the normal decision."""
    rows, unreadable = shadow_rows_from_roots(roots)
    return consider_enforcement(rows, min_shadowed=min_shadowed,
                                rate_bar=rate_bar,
                                unreadable=unreadable)


def record_enforcement_decision(decision: EnforcementDecision,
                                path) -> None:
    """Write the decision record (the explicit act — recorded,
    not presumed; the caller chooses the location)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(decision.to_dict(), indent=2) + "\n",
                 encoding="utf-8")


def load_enforcement_decision(path) \
        -> "EnforcementDecision | None":
    """Tolerant read: a missing or malformed record is None (an
    unrecorded decision), never a crash."""
    p = Path(path)
    if not p.is_file():
        return None
    try:
        return EnforcementDecision.from_dict(json.loads(
            p.read_text(encoding="utf-8", errors="replace")))
    except json.JSONDecodeError:
        return None
    except OSError:
        # RR38-49's twin shape: the file vanished between is_file()
        # and the read (a raced sweep) — an absent record, not a crash
        return None
