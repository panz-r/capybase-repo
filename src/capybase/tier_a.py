"""M8 / RP15 (S29-313c's correction 1 — the draft's sequence step
14, promoted from a clause inside RP10 to its own GATED
CONSIDERATION task): should the planner bypass Git entirely
(TIER-A)? The answer is a RECORDED DECISION, never a presumption:
TIER-A is considered ONLY when RP13's plan-correctness metric is
ESSENTIALLY PERFECT over the clean-Git oracle corpus — every
judged clean case tree-OID-equal — and the corpus is a corpus, not
an anecdote.

THE TWO BARS:
- THE RATE BAR (default 1.0): "essentially perfect" means EVERY
  judged case correct. Not 0.97 — a bypass that mismatches 3% of
  the cases git handles cleanly is a regression machine, and the
  whole point of the oracle was to prove the planner reproduces
  git before ever standing in for it.
- THE CORPUS BAR (default 30 judged cases): a perfect rate over
  three fixtures is not evidence. The parameter is open precisely
  because the draft's corpus is "thousands" — a real harvest
  raises it, a smoke corpus lowers it, and the RECORD always
  carries the bar used so a later reader re-derives the decision.

NOT NOW is a first-class outcome — the honest answer while no
corpus has been measured. The decision names WHICH bar failed and
by how much; nothing about it enables or disables anything (the
Tier-A mechanism itself does not exist and is not built here).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

#: "essentially perfect" — every judged clean-Git case correct
RATE_BAR = 1.0
#: a corpus, not an anecdote (the draft's corpus is thousands)
MIN_JUDGED = 30

READY = "ready"
NOT_NOW = "not_now"


@dataclass(frozen=True)
class TierADecision:
    """One recorded consideration. The inputs ride verbatim — a
    later reader re-derives the verdict from the record alone."""

    decision: str                  # "ready" | "not_now"
    correctness_rate: "float | None"
    judged: int
    rate_bar: float
    min_judged: int
    rationale: tuple[str, ...] = ()
    decided_at: str = ""

    def to_dict(self) -> dict:
        d = asdict(self)
        d["rationale"] = list(self.rationale)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "TierADecision | None":
        if not isinstance(d, dict) or d.get("decision") not in (
                READY, NOT_NOW):
            return None
        try:
            from capybase.numeric import finite_float
            # RR35-39: the round-trip wall — NaN is truthy, so
            # `nan or RATE_BAR` KEPT it and from_dict loaded the bare
            # token back; a non-positive bar is equally vacuous.
            # Both map to the documented default.
            _mj = int(d.get("min_judged") or MIN_JUDGED)
            if _mj <= 0:
                _mj = MIN_JUDGED
            return cls(
                decision=str(d["decision"]),
                correctness_rate=(None if d.get(
                    "correctness_rate") is None
                    else finite_float(d["correctness_rate"], None)),
                judged=int(d.get("judged") or 0),
                rate_bar=finite_float(
                    d.get("rate_bar") or RATE_BAR, RATE_BAR),
                min_judged=_mj,
                rationale=tuple(str(x) for x in
                                (d.get("rationale") or ())),
                decided_at=str(d.get("decided_at") or ""))
        except (KeyError, TypeError, ValueError):
            return None


def consider_tier_a(correctness_rate, judged: int, *,
                    rate_bar: float = RATE_BAR,
                    min_judged: int = MIN_JUDGED) -> TierADecision:
    """The gated consideration over the measured inputs. Every
    branch names itself — NOT NOW is the honest default, and a
    READY verdict requires BOTH bars.

    RR35-39 (RF-722): the bar intake wall — ``x < nan`` and
    ``judged < -3`` are both False, so a non-finite or non-positive
    bar made the two-bars gate VACUOUS (READY required nothing) and
    the record round-tripped the NaN it printed. A garbage bar
    becomes the documented default here (the verdict stays gated,
    never vacuous); the CLI names the refusal for flag-supplied
    values before any work runs."""
    from capybase.numeric import finite_float
    rate_bar = finite_float(rate_bar, RATE_BAR)
    if rate_bar <= 0:
        rate_bar = RATE_BAR
    if not isinstance(min_judged, int) or isinstance(min_judged, bool) \
            or min_judged <= 0:
        min_judged = MIN_JUDGED
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    if correctness_rate is None:
        return TierADecision(
            NOT_NOW, None, judged, rate_bar, min_judged,
            ("nothing has been judged — the oracle corpus has not "
             "been measured; the gate's own answer is not now",
             ), now)
    # RR42-15: RR35-39 walled the BARS but not the OPERANDS — `nan <
    # bar` is False, so a non-finite rate or judged count failed both
    # comparisons vacuously and read READY ("essentially perfect over
    # nan judged cases (nan%)"). The operands join the wall (RF-848's
    # TYPE+DOMAIN law at its flagship seat): an unmeasurable input is
    # an honest NOT NOW, never a vacuous pass. The record carries no
    # non-finite (atomic_write_json refuses NaN by design).
    import math as _math
    if (isinstance(correctness_rate, bool)
            or not isinstance(correctness_rate, (int, float))
            or not _math.isfinite(correctness_rate)
            or isinstance(judged, bool)
            or not isinstance(judged, (int, float))
            or not _math.isfinite(judged)):
        return TierADecision(
            NOT_NOW, None, 0, rate_bar, min_judged,
            (f"the measured inputs are not measurements "
             f"(rate={correctness_rate!r}, judged={judged!r}) — an "
             f"unmeasurable rate is not evidence; not now",), now)
    if judged < min_judged:
        return TierADecision(
            NOT_NOW, correctness_rate, judged, rate_bar, min_judged,
            (f"the corpus is not a corpus yet: {judged} judged "
             f"< the bar {min_judged} — a perfect rate over an "
             f"anecdote is not evidence",), now)
    if correctness_rate < rate_bar:
        return TierADecision(
            NOT_NOW, correctness_rate, judged, rate_bar, min_judged,
            (f"the rate is not essentially perfect: "
             f"{correctness_rate:.1%} < the bar {rate_bar:.1%} — "
             f"a bypass that mismatches clean cases is a "
             f"regression machine",), now)
    return TierADecision(
        READY, correctness_rate, judged, rate_bar, min_judged,
        (f"essentially perfect over {judged} judged clean-Git "
         f"cases ({correctness_rate:.1%}) — the planner reproduces "
         f"git's own trees; the Tier-A mechanism may be BUILT "
         f"(the decision enables nothing by itself)",), now)


def consider_from_roots(roots, *, rate_bar: float = RATE_BAR,
                        min_judged: int = MIN_JUDGED) \
        -> TierADecision:
    """The consideration over measured journals: the RP13 funnel
    projection's correctness tallies (the plan_correctness events;
    NOT_CLEAN never judged — the oracle's own law)."""
    from capybase.plan_funnel import aggregate_roots
    stats = aggregate_roots(list(roots))
    judged = (stats.correctness.get("correct", 0)
              + stats.correctness.get("mismatch", 0))
    return consider_tier_a(stats.correctness_rate, judged,
                           rate_bar=rate_bar,
                           min_judged=min_judged)


def record_tier_a(decision: TierADecision, path) -> None:
    """Write the decision record (the explicit act — recorded, not
    presumed; the caller chooses the location)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    # RR22-01: atomic (tmp + rename), the s27-85/RR21-54 artifact
    # law — a kill mid-write left a TORN record that load_tier_a's
    # tolerance then read as None, silently erasing an approved,
    # calibrated READY decision. RR35-38 (RF-721): the ONE shared
    # spelling — pid-tagged tmp (a concurrent --record no longer
    # collides), finally-cleanup of a partial tmp, allow_nan=False
    # at the seat (a NaN bar can no longer persist as a bare token).
    from capybase.atomic_io import atomic_write_json
    atomic_write_json(p, decision.to_dict(), indent=2, newline=True)


def load_tier_a(path) -> "TierADecision | None":
    """Tolerant read: a missing or malformed record is None (an
    unrecorded decision), never a crash."""
    p = Path(path)
    if not p.is_file():
        return None
    try:
        return TierADecision.from_dict(json.loads(
            p.read_text(encoding="utf-8", errors="replace")))
    except (json.JSONDecodeError, OSError):
        # RR18-54: OSError joins the tolerance — the file can vanish
        # or lose permissions between is_file() and read_text() (a
        # concurrent clean/sweep unlinking decision files); the
        # docstring's own contract ('never a crash') applies to the
        # READ as much as to the parse.
        return None
