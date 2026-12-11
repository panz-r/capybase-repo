"""P71 (S29-253's M6-D): CALIBRATION BY REPAIR SUBTASK — model
capability is not one scalar and no model change is required. The
configured endpoint is PROBED on the five repair subtasks
(candidate-selection, strict-JSON, typed-plan, exact-span,
multi-edit-atomic reliability) with tiny deterministic asks; the
profile ROUTES the repair ladder — rungs whose prerequisite
reliability is below the floor are skipped (the calls go to the rungs
the model can actually do).

THE PROBES ARE CHEAP BY DESIGN: one small ask per subtask per trial
(default 1), never touching a real repair. They are OPT-IN
(CAPYBASE_REPAIR_CALIBRATION=1) — probing spends model calls, and
the scripted test clients must not see their budgets consumed.

(Distinct from calibration.py — that is the learned risk-routing
threshold; this is the repair ladder's capability profile.)"""

from __future__ import annotations

import json
from dataclasses import dataclass

#: A subtask scoring below the floor is routed AWAY (its rung skipped).
PROBE_FLOOR = 0.5


@dataclass
class RepairProfile:
    """Per-subtask reliability of the configured endpoint (0.0..1.0)."""

    candidate_selection: float
    strict_json: float
    typed_plan: float
    exact_span: float
    multi_edit_atomic: float

    def as_dict(self) -> dict:
        return {
            "candidate_selection": self.candidate_selection,
            "strict_json": self.strict_json,
            "typed_plan": self.typed_plan,
            "exact_span": self.exact_span,
            "multi_edit_atomic": self.multi_edit_atomic,
        }

    def routing(self, *, floor: float = PROBE_FLOOR) -> dict[str, bool]:
        """Rung -> allowed, by the subtask each rung depends on. Rung 5
        (whole-file FREEFORM) has no prerequisite and is always
        allowed; the deterministic ladder never consults this."""
        return {
            "chooser": self.candidate_selection >= floor,
            "template_fill": self.strict_json >= floor,
            "typed_plan": self.typed_plan >= floor,
            "replace_region": self.exact_span >= floor,
            # RR35-16: the multi_edit_atomic key is DELETED — the
            # RR25-18 comment above documented the gap it claimed to
            # have closed ("probed, scored, serialized, and consulted
            # by nothing"); a routing verdict with no consumer is a
            # contract that exists only in comments (the §3.1 law).
            # The probe still runs and scores (repair telemetry);
            # the key returns the day a rung guard consumes it.
            "freeform": True,
        }


def _complete(client, model, prompt, *, max_tokens=64):
    resp = client.complete(
        messages=[{"role": "user", "content": prompt}],
        model=model, temperature=0.0, max_tokens=max_tokens,
        json_mode=True)
    return (getattr(resp, "text", "") or "").strip()


def _parse_json(text: str):
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch != "{":
            continue
        try:
            d, _ = decoder.raw_decode(text, i)
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict):
            return d
    return None


def _probe_strict_json(client, model) -> bool:
    d = _parse_json(_complete(
        client, model,
        'Answer with STRICT JSON only: {"ok": true}'))
    return d is not None and d.get("ok") is True


def _probe_candidate_selection(client, model) -> bool:
    d = _parse_json(_complete(
        client, model,
        'Which fruit is red? Answer with STRICT JSON only: '
        '{"choice": <index>}\n'
        "0: spinach\n1: apple\n2: celery"))
    c = d.get("choice") if d else None
    return isinstance(c, int) and not isinstance(c, bool) and c == 1


_TYPED_SNIPPET = (
    "def area(r):\n"
    "    return legacy_circle_area(r)\n")


def _probe_typed_plan(client, model) -> bool:
    d = _parse_json(_complete(
        client, model,
        "A stale call must be renamed. Answer with STRICT JSON only, "
        'one object: {"kind": "UPDATE_CALL", "file": "shapes.py", '
        '"old_call": "<the exact stale call text>", "new_call": '
        '"modern_circle_area(r)", "rationale": "..."}\n'
        f"```\n{_TYPED_SNIPPET}```"))
    return d is not None and d.get("kind") == "UPDATE_CALL" and \
        d.get("old_call") == "legacy_circle_area(r)"


_EXACT_SNIPPET = "def f(h):\n    return host\n"

#: RR19-57: the probe's own instruction — "copy ONE line of the
#: snippet VERBATIM" — defines the pass bar: a COMPLETE line. The old
#: substring containment let "" / " " / "\n" / any fragment pass (a
#: model that quoted nothing scored 1.0 and routed real repairs to
#: replace_region), and a missing old_text key raised TypeError.
_VALID_LINES = {line.strip() for line in _EXACT_SNIPPET.splitlines()
                if line.strip()}


def _probe_exact_span(client, model) -> bool:
    d = _parse_json(_complete(
        client, model,
        "Quote-and-replace. Answer with STRICT JSON only: "
        '{"kind": "REPLACE_REGION", "old_text": "<copy ONE line of '
        'the snippet VERBATIM>", "new_text": "    return h"}\n'
        f"```\n{_EXACT_SNIPPET}```"))
    if d is None or d.get("kind") != "REPLACE_REGION":
        return False
    quoted = d.get("old_text")
    # RR25-18: the probe is QUOTE-AND-REPLACE — RR19-57 tightened
    # the quote side and never checked the replacement: a response
    # omitting new_text (or answering "") passed and routed real
    # repairs to a rung whose every edit is a no-op
    new_text = d.get("new_text")
    return (isinstance(quoted, str)
            and quoted.strip() in _VALID_LINES
            and isinstance(new_text, str)
            and bool(new_text.strip()))


def _probe_multi_edit(client, model) -> bool:
    d = _parse_json(_complete(
        client, model,
        'Two files each need one fix. Answer with STRICT JSON only: '
        '{"operations": [<two objects>, each {"kind": "REPLACE_REGION",'
        ' "file": "a.py"|"b.py", "old_text": "...", "new_text": "..."}]'
        "}\n"
        "a.py contains: alpha = 1\nb.py contains: beta = 2\n"
        "Change alpha to 10 in a.py and beta to 20 in b.py."))
    ops = d.get("operations") if d else None
    if not isinstance(ops, list) or len(ops) != 2:
        return False
    # RR25-18: content-blind no more — the prompt names the exact
    # before/after per file, and a model that echoes the '...'
    # placeholders, swaps the files' contents, or omits the texts
    # entirely scored 1.0 and routed real multi-file repairs to a
    # rung where every edit fails preimage verification
    _EXPECTED = {
        "a.py": ("alpha = 1", "alpha = 10"),
        "b.py": ("beta = 2", "beta = 20"),
    }
    files = set()
    for o in ops:
        if not isinstance(o, dict):
            return False
        if o.get("kind") != "REPLACE_REGION":
            return False
        f = o.get("file")
        if f not in _EXPECTED:
            return False
        old_t, new_t = o.get("old_text"), o.get("new_text")
        want_old, want_new = _EXPECTED[f]
        if not (isinstance(old_t, str) and isinstance(new_t, str)):
            return False
        if (old_t.strip() != want_old
                or new_t.strip() != want_new):
            return False
        files.add(f)
    return files == {"a.py", "b.py"}


def probe_repair_profile(client, model, *, trials: int = 1) \
        -> RepairProfile:
    """Probe the endpoint on the five subtasks; each scores passes
    over trials. A client that raises scores 0 for that subtask —
    the probes never propagate (calibration must not break a run)."""
    probes = (
        ("candidate_selection", _probe_candidate_selection),
        ("strict_json", _probe_strict_json),
        ("typed_plan", _probe_typed_plan),
        ("exact_span", _probe_exact_span),
        ("multi_edit_atomic", _probe_multi_edit),
    )
    # RR25-18: trials=0 used to clamp UP to 1 — five live LLM
    # completions for a caller that asked to probe nothing; and a
    # bool is an int subclass (trials=True == one trial, silently)
    if isinstance(trials, bool) or not isinstance(trials, int) \
            or trials < 1:
        raise ValueError(
            f"trials must be a positive integer, got {trials!r}")
    scores: dict[str, float] = {}
    for name, probe in probes:
        passed = 0
        for _ in range(trials):
            try:
                if probe(client, model):
                    passed += 1
            except Exception:  # noqa: BLE001 — never propagate
                pass
        scores[name] = passed / trials
    return RepairProfile(**scores)


#: M10-15: the ladder's SYNTHESIS rungs in legacy order (the
#: tie order). The chooser (rung 1) is NOT here — selection is
#: DATAFLOW-first: it feeds the synthesis rungs their candidate
#: and P71's routing gate still governs it. Freeform (rung 5)
#: is NOT here — structurally LAST, the guaranteed fallback.
SYNTHESIS_RUNGS = ("template_fill", "typed_plan",
                   "replace_region")

#: rung -> the calibrated subtask it depends on
RUNG_SUBTASK = {"chooser": "candidate_selection",
                "template_fill": "strict_json",
                "typed_plan": "typed_plan",
                "replace_region": "exact_span"}


def order_rungs(profile: RepairProfile) -> "tuple[tuple, list]":
    """M10-15: order the synthesis rungs by calibrated
    reliability DESCENDING (strongest first); ties keep the
    legacy ladder order (a stable sort — deterministic);
    freeform stays last and the chooser stays first by
    structure, not by score. Returns (ordered, ranking) — the
    ranking rides the journal so the ordering is re-derivable.
    ORDERING ONLY: every rung still runs its unchanged
    guards, and a decline falls through exactly as before."""
    # the rung->attribute mapping is RUNG_SUBTASK's alone: a synthesis
    # rung added to SYNTHESIS_RUNGS needs one table entry, not a second
    # spelling here (a local copy raised KeyError at the sort)
    subtask = {r: getattr(profile, RUNG_SUBTASK[r])
               for r in SYNTHESIS_RUNGS}
    ordered = sorted(SYNTHESIS_RUNGS,
                     key=lambda r: -subtask[r])
    ranking = [{"rung": r, "subtask": RUNG_SUBTASK[r],
                "score": subtask[r]} for r in ordered]
    return tuple(ordered), ranking


def _score_ok(v) -> bool:
    """A subtask score as the PROBED profile writes them: a
    real number in [0.0, 1.0] (passes over trials). TYPE, not
    coercibility — the M10-12-review lesson applied at this
    seam: bool is an int subclass (true -> 1.0 laundered a
    boolean into a score), numeric strings coerce, and NaN
    passes float() while making every comparison a lie (the
    range check rejects it — NaN comparisons are False)."""
    return (isinstance(v, (int, float))
            and not isinstance(v, bool)
            and 0.0 <= v <= 1.0)


def profile_from_json(text: str) -> "RepairProfile | None":
    """M10-15's injection seam: a JSON dict carrying the five
    subtask scores becomes a profile directly (the evaluation
    posture — synthetic profiles without probe calls). STRICT:
    every score must be a real number in [0, 1] as the probed
    profile writes them (the review's live probe: bools,
    numeric strings, out-of-range, and NaN all coerced clean
    through float() before the fix). None on anything else
    (the caller journals the decline — a silent fail-open is
    the law's violation)."""
    try:
        d = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(d, dict):
        return None
    if not all(_score_ok(d.get(k)) for k in (
            "candidate_selection", "strict_json", "typed_plan",
            "exact_span", "multi_edit_atomic")):
        return None
    return RepairProfile(
        candidate_selection=d["candidate_selection"],
        strict_json=d["strict_json"],
        typed_plan=d["typed_plan"],
        exact_span=d["exact_span"],
        multi_edit_atomic=d["multi_edit_atomic"])
