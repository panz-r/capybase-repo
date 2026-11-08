"""M9 / SA17 (S29-313f, M9-W): THE SEMANTIC SHADOW POLICY —
normal decision + shadow: the semantic gate runs beside the
pipeline WITHOUT affecting it, recording would_accept /
would_reject / counterexamples, so the SILENT-WRONG-MERGE
RATE is learned BEFORE anything is enforced. The Gate B
pattern (RP16's shadow planning and P75's instrumentation
are the ancestors; this is the semantic side's).

THE POLICY (v1, deliberately simple): the semantic gate would
REJECT a candidate that carries ANY counterexample — every
witness is a behavioral loss the current structural gates did
not see — and would ACCEPT a witness-free run. The verdict
NEVER touches the real decision: ``normal_accepted`` rides
along as what the pipeline actually did, and
``silent_wrong_merge`` names the disagreement that matters
(the pipeline accepted; the semantic gate would not have).
That rate — not any single verdict — is what decides whether
the semantic gate may someday enforce.

THE EVENT: ``event()`` returns the semantic_assurance_shadow
payload — the registration's fields verbatim
(would_accept/would_reject/counterexamples) plus the context
that makes them readable (normal_accepted, the disagreement
flag, the levels that ran, the stop reason from SA16's
vocabulary). The wiring (SA21) emits it beside the normal
decision, fail-open, never a gate.

THE SUMMARY: shadow_summary folds verdict rows into the rate,
DEDUPED by the row's signature (the journal-copies lesson,
P19's: one row per (counterexample set, normal decision) —
replayed journals must not double-count a shadow the funnel
already saw).
"""

from __future__ import annotations

from dataclasses import dataclass

from capybase.counterexample import Counterexample
from capybase.ladder import (
    STOP_ALL_LEVELS_RAN,
    STOP_BUDGET_EXHAUSTED,
    STOP_COUNTEREXAMPLE_FOUND,
    STOP_SUFFICIENTLY_EVIDENCED,
)

#: the run loop's stop vocabulary (SA16's, imported for the
#: closed check)
_STOP_REASONS = frozenset({
    STOP_SUFFICIENTLY_EVIDENCED, STOP_COUNTEREXAMPLE_FOUND,
    STOP_BUDGET_EXHAUSTED, STOP_ALL_LEVELS_RAN,
})

#: RR31-30: the shared event key — the emit twin (the
#: orchestrator's shadow seat) and every reader (the SA
#: funnel) name the SAME constant; a bare literal at one site
#: is the alone-leg rename breakage RR30-39 fixed elsewhere.
SA_SHADOW_EVENT = "semantic_assurance_shadow"


@dataclass(frozen=True)
class ShadowVerdict:
    """One shadow row: what the pipeline did, what the
    semantic gate WOULD have done, and the disagreement that
    matters. Never a decision — a measurement."""

    subject: str                  # the shadowed case/step's identity
    normal_accepted: bool
    would_accept: bool
    would_reject: bool
    silent_wrong_merge: bool
    counterexample_ids: tuple = ()
    levels_run: tuple = ()
    stop_reason: str = ""

    def __post_init__(self) -> None:
        # RR26-08: coerce to IMMUTABLE tuples — deserialized rows
        # and harness-built rows carry plain lists, and the dedup
        # fold's set key crashed on the unhashable member before
        # the first comparison
        if not isinstance(self.counterexample_ids, tuple):
            object.__setattr__(self, "counterexample_ids",
                               tuple(self.counterexample_ids))
        if not isinstance(self.levels_run, tuple):
            object.__setattr__(self, "levels_run",
                               tuple(self.levels_run))

    def to_dict(self) -> dict:
        return {
            "subject": self.subject,
            "normal_accepted": self.normal_accepted,
            "would_accept": self.would_accept,
            "would_reject": self.would_reject,
            "silent_wrong_merge": self.silent_wrong_merge,
            "counterexample_ids": list(self.counterexample_ids),
            "levels_run": list(self.levels_run),
            "stop_reason": self.stop_reason,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ShadowVerdict":
        if not isinstance(d, dict):
            raise ValueError(
                f"shadow verdict must be a dict, got "
                f"{type(d).__name__}")
        for field in ("normal_accepted", "would_accept",
                      "would_reject", "silent_wrong_merge"):
            if not isinstance(d.get(field), bool):
                raise ValueError(
                    f"shadow verdict {field} must be a bool, "
                    f"got {type(d.get(field)).__name__}")
        ids_raw = d.get("counterexample_ids", [])
        levels_raw = d.get("levels_run", [])
        if not isinstance(ids_raw, list) \
                or not isinstance(levels_raw, list):
            raise ValueError(
                "shadow verdict counterexample_ids/levels_run "
                "must be lists")
        for item in ids_raw:
            if not isinstance(item, str):
                raise ValueError(
                    "shadow verdict counterexample ids must be "
                    f"strings, got {type(item).__name__}")
        # RR30-37: the constructor's two invariants, mirrored —
        # from_dict exists to round-trip them, but validated only
        # list-ness/int-ness/strict ascent: levels_run=[] ("zero
        # levels means nothing was measured") and [-1] (negatives
        # are not levels any walker produces) both deserialized and
        # folded through dedup_verdicts into the rung-coverage union.
        if not levels_raw:
            raise ValueError(
                "a shadow verdict names the levels that ran — "
                "zero levels means nothing was measured")
        for item in levels_raw:
            if isinstance(item, bool) \
                    or not isinstance(item, int):
                raise ValueError(
                    "shadow verdict levels must be integers, "
                    f"got {type(item).__name__}")
            if item < 0:
                raise ValueError(
                    "shadow verdict levels must be non-negative "
                    f"(the ladder's rungs are 0-based), got {item}")
        subject = d.get("subject", "")
        if not isinstance(subject, str) or not subject:
            raise ValueError(
                "a shadow verdict names its SUBJECT (the "
                "shadowed case/step's identity) — two cases "
                "with the same witness shape are two rows, not "
                "one")
        stop = d.get("stop_reason", "")
        if not isinstance(stop, str):
            raise ValueError(
                "shadow verdict stop_reason must be a string")
        if stop and stop not in _STOP_REASONS:
            raise ValueError(
                f"shadow verdict stop_reason {stop!r} is "
                f"outside SA16's vocabulary")
        # the consistency the fields must hold among
        # themselves: the counterfactual is one decision, and
        # the disagreement flag is its product
        if d["would_accept"] == d["would_reject"]:
            raise ValueError(
                "a shadow verdict cannot accept and reject "
                "simultaneously (or refuse both)")
        expected_disagreement = (d["normal_accepted"]
                                 and d["would_reject"])
        if d["silent_wrong_merge"] != expected_disagreement:
            raise ValueError(
                "shadow verdict silent_wrong_merge must equal "
                "normal_accepted AND would_reject")
        if list(levels_raw) != sorted(levels_raw) \
                or len(set(levels_raw)) != len(levels_raw):
            raise ValueError(
                "shadow verdict levels must be strictly ascending "
                "— each rung runs once; the ladder walks in order")
        return cls(
            subject=subject,
            normal_accepted=d["normal_accepted"],
            would_accept=d["would_accept"],
            would_reject=d["would_reject"],
            silent_wrong_merge=d["silent_wrong_merge"],
            # RR41-18 (RF-857): the READ leg speaks the factory's
            # canonical form (RR15-30 — the dedup key treats the
            # witness set as a SET; encounter order is run timing, not
            # identity) — a journal written by a producer that skipped
            # the factory replayed in a different order and
            # double-counted the shadow rate
            counterexample_ids=tuple(sorted(set(ids_raw))),
            levels_run=tuple(levels_raw),
            stop_reason=stop,
        )

    def event(self) -> dict:
        """The semantic_assurance_shadow payload (SA21's wiring
        emits it beside the normal decision, fail-open, never
        a gate)."""
        return dict(self.to_dict())

    #: ABOUT shadows, not a pytest test
    __test__ = False


def shadow_verdict(*, subject: str, normal_accepted: bool,
                   counterexamples, levels_run,
                   stop_reason: str) -> ShadowVerdict:
    """The policy: any counterexample -> the semantic gate
    would REJECT (every witness is a behavioral loss the
    structural gates did not see); none -> would ACCEPT. The
    verdict records what the pipeline ACTUALLY did beside it,
    and silent_wrong_merge names the disagreement — the rate
    over many rows is what decides whether enforcement may
    ever turn on."""
    if not isinstance(subject, str) or not subject:
        raise ValueError(
            "a shadow verdict names its SUBJECT — the shadowed "
            "case/step's identity (the dedup key needs it: "
            "witness ids are content-derived and collide across "
            "cases)")
    if not isinstance(normal_accepted, bool):
        raise ValueError(
            "normal_accepted must be a bool, got "
            f"{type(normal_accepted).__name__}")
    witnesses = list(counterexamples)
    for cx in witnesses:
        if not isinstance(cx, Counterexample):
            raise ValueError(
                "the shadow policy judges Counterexamples, got "
                f"{type(cx).__name__}")
    levels = tuple(levels_run)
    if not levels:
        raise ValueError(
            "a shadow verdict names the levels that ran — "
            "zero levels means nothing was measured")
    for level in levels:
        if isinstance(level, bool) \
                or not isinstance(level, int):
            raise ValueError(
                "levels_run must be integers, got "
                f"{type(level).__name__}")
        # RR19-23 (calibrated): the ladder's vocabulary is 0-BASED
        # (L0 is the first rung — the orchestrator emits (0, 2));
        # negatives are not levels any walker produces.
        if level < 0:
            raise ValueError(
                "levels_run must be non-negative (the ladder's "
                f"rungs are 0-based), got {level}")
    if any(levels[i] >= levels[i + 1]
           for i in range(len(levels) - 1)):
        raise ValueError(
            "levels_run must be strictly ascending — each rung "
            "runs once; the ladder walks in order")
    if stop_reason not in _STOP_REASONS:
        raise ValueError(
            f"stop_reason {stop_reason!r} is outside SA16's "
            f"vocabulary")
    would_reject = bool(witnesses)
    would_accept = not would_reject
    return ShadowVerdict(
        subject=subject,
        normal_accepted=normal_accepted,
        would_accept=would_accept,
        would_reject=would_reject,
        silent_wrong_merge=bool(normal_accepted
                                and would_reject),
        # RR15-30: CANONICAL (sorted) order — the dedup key treats
        # the witness set as a SET; encounter order is run timing,
        # not identity, and replayed journals enumerated witnesses
        # in differing orders and double-counted the shadow rate.
        counterexample_ids=tuple(sorted({
            cx.counterexample_id for cx in witnesses})),
        levels_run=levels,
        stop_reason=stop_reason)


def dedup_verdicts(verdicts) -> list:
    """The journal-copies fold (the P19 lesson): one row per
    (subject, witness set, normal decision) — a replayed journal
    must not double-count a shadow the funnel already saw. THE
    SHARED FOLD: shadow_summary's rate and SA22's enforcement-
    level evidence both consume this, so they can never disagree
    about what a corpus row IS."""
    seen: set = set()
    rows: list = []
    for verdict in verdicts:
        if not isinstance(verdict, ShadowVerdict):
            raise ValueError(
                "shadow rows fold ShadowVerdicts, got "
                f"{type(verdict).__name__}")
        # RR19-23: the run's SHAPE is part of the row's identity —
        # an aborted L0 run and a complete (0, 1, 2) walk of the
        # same clean subject are DIFFERENT measurements (levels_run
        # feeds SA22's rung-coverage union); replay copies carry
        # identical fields and still collapse.
        key = (verdict.subject,
               verdict.counterexample_ids,
               verdict.normal_accepted,
               verdict.levels_run,
               verdict.stop_reason)
        if key in seen:
            continue
        seen.add(key)
        rows.append(verdict)
    return rows


def shadow_summary(verdicts) -> dict:
    """Fold shadow rows into the rate the policy exists to
    learn — DEDUPED by dedup_verdicts (the journal-copies
    lesson)."""
    rows = dedup_verdicts(verdicts)
    silent = sum(1 for v in rows if v.silent_wrong_merge)
    return {
        "rows": len(rows),
        "would_accept": sum(1 for v in rows if v.would_accept),
        "would_reject": sum(1 for v in rows if v.would_reject),
        "silent_wrong_merge": silent,
        "silent_wrong_merge_rate":
            (silent / len(rows)) if rows else 0.0,
    }
