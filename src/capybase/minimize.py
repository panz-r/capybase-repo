"""M9 / SA7 (S29-313f, M9-H): COUNTEREXAMPLE MINIMIZATION —
delta debugging over the STRUCTURED input, shrinking the fumbled
witness to the minimal one ({"timeout": 0}, not 4KB of noise)
before it reaches a model or the evidence store.

THE DOCTRINE (the registration's, verbatim in spirit): the
minimizer debugs the INPUT IR, not raw bytes — SA8's generators
produce structured inputs and SA6's minimal_input is the JSON
value space (dicts, lists, strings, numbers, bools, None). Three
structure-aware moves: DICT keys drop greedily (one at a time,
sorted order for determinism), LISTS shrink by classic ddmin
(chunk removal, granularity escalation), and SCALARS walk a
small simplification ladder (int -> 0 -> 1, str -> "" -> "0",
bool -> False — bool checked BEFORE int, the recurring
subclass lesson).

THE SHRINK INVARIANT (load-bearing): the minimized input must
reproduce the SAME classification — the same class, the same
derived expectation, the same candidate divergence — not merely
ANY failure. A minimized input that flips to a different
violation has minimized a different bug, which is dishonest.
The oracle is the CALLER's (probes are data; execution is the
executor's — each predicate call may run all four versions);
``same_violation`` builds the predicate over classifications so
the SA11 wiring composes: input -> run_behavior_probe ->
classify_behavior -> same_violation(baseline).

THE HONESTY RULES: (1) the baseline is verified FIRST — an
input that does not reproduce yields itself back with
``baseline_reproduced`` False (you cannot minimize what does
not reproduce); (2) every accepted candidate was verified, so
any structure the minimizer returns was verified as it was
assembled; (3) THE BELT — the final result is re-checked once
more no matter what (a flaky oracle fails there, and the
ORIGINAL input comes back rather than a wrong witness —
``final_recheck_passed`` False names it; the unstable-probe
doctrine, SA15's DeterminismProfile refines later); (4) THE
BUDGET — predicate calls are capped (``max_calls``; the real
oracle is expensive), exhaustion stops shrinking and returns
the verified best-so-far, and the belt still runs (it may
exceed the budget by exactly one call — the invariant outranks
    the budget); (5) answers are cached by candidate serialization
    (repeated candidates do not re-run the executor — the cache's
    equivalence class is the JSON-canonical form, so
    JSON-indistinguishable candidates share an answer, which is
    exactly right for the sanctioned oracle: the executor
    JSON-serializes the input anyway).
"""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, replace

from capybase.semantic_assurance import BehaviorClassification


@dataclass(frozen=True)
class MinimizationReport:
    """What the shrink did — journaled beside the minimized
    counterexample so the store knows HOW minimal 'minimal' is
    (and whether to trust it)."""

    original_size: int
    minimized_size: int
    predicate_calls: int          # real oracle invocations
    cache_hits: int = 0
    budget_exhausted: bool = False
    baseline_reproduced: bool = True
    final_recheck_passed: bool = True

    def to_dict(self) -> dict:
        return {
            "original_size": self.original_size,
            "minimized_size": self.minimized_size,
            "predicate_calls": self.predicate_calls,
            "cache_hits": self.cache_hits,
            "budget_exhausted": self.budget_exhausted,
            "baseline_reproduced": self.baseline_reproduced,
            "final_recheck_passed": self.final_recheck_passed,
        }


def _size(value) -> int:
    """A deterministic size metric (JSON dump length) — for the
    report's monotonicity claim, never for correctness."""
    try:
        return len(json.dumps(value, sort_keys=True, default=str))
    except (TypeError, ValueError):
        return len(str(value))


def _simplifications(value) -> tuple:
    """The scalar ladder — smallest-first candidates the value
    can become. bool BEFORE int (bool is an int subclass, the
    recurring laundering lesson)."""
    if isinstance(value, bool):
        return (False,)
    if isinstance(value, int):
        return (0, 1)
    if isinstance(value, float):
        return (0.0,)
    if isinstance(value, str):
        return ("", "0")
    return ()


class _Oracle:
    """The caller's predicate, wrapped with the budget, the
    cache, and the call accounting. ``verify`` returns False
    when the budget is exhausted (a candidate you cannot try is
    a candidate you cannot accept); ``force`` bypasses the
    budget for the final belt — the invariant outranks it."""

    def __init__(self, predicate, max_calls: int):
        self._predicate = predicate
        self._max_calls = max_calls
        self.calls = 0
        self.cache_hits = 0
        self._cache: dict = {}

    @property
    def exhausted(self) -> bool:
        return self.calls >= self._max_calls

    def verify(self, candidate, *, force: bool = False,
               fresh: bool = False) -> bool:
        """``force`` bypasses the budget; ``fresh`` bypasses the
        CACHE too — the final belt uses both, because a cached
        True can never fail and a belt that cannot fail is not a
        belt (the live probe's find: the flaky-oracle guard was
        dead code behind the cache)."""
        try:
            key = json.dumps(candidate, sort_keys=True,
                             default=str)
        except (TypeError, ValueError):
            key = repr(candidate)
        if key in self._cache and not fresh:
            self.cache_hits += 1
            return self._cache[key]
        if self.exhausted and not force:
            return False
        self.calls += 1
        result = bool(self._predicate(candidate))
        self._cache[key] = result
        return result


def _ddmin(items: list, rebuild, oracle: _Oracle) -> list:
    """Classic delta debugging over a list: try removing each
    chunk (testing its complement); on success, grow the chunk
    size again (n-1); on failure, split finer; stop at item
    granularity."""
    current = list(items)
    # RR24-50: the empty list is the CHEAPEST first candidate —
    # the loop's len >= 2 floor and the < 2 early return together
    # made a list reducible to nothing STUCK at one survivor (the
    # failure independent of the contents), and _minimize_value
    # then shrank the survivor's scalar, polluting the witness
    # with a spurious [""] / [0].
    if len(current) >= 1 and not oracle.exhausted \
            and oracle.verify(rebuild([])):
        return []
    if len(current) < 2:
        return current
    n = 2
    while len(current) >= 2 and not oracle.exhausted:
        chunk = max(1, -(-len(current) // n))
        reduced = False
        start = 0
        while start < len(current) and not oracle.exhausted:
            cand = current[:start] + current[start + chunk:]
            if oracle.verify(rebuild(cand)):
                current = cand
                n = max(n - 1, 2)
                reduced = True
                break
            start += chunk
        if not reduced:
            if n >= len(current):
                break
            n = min(len(current), n * 2)
    return current


def _minimize_value(value, rebuild, oracle: _Oracle):
    """Shrink one JSON value in place of its position: dict keys
    drop greedily then surviving values recurse; lists ddmin
    then items recurse (each recursive accept verified against
    the whole with the CURRENT siblings — the assembly is only
    ever mutated on a verified candidate); scalars walk the
    ladder."""
    if isinstance(value, dict):
        current = dict(value)
        removed = True
        while removed and not oracle.exhausted:
            removed = False
            for key in sorted(current):
                cand = {k: v for k, v in current.items()
                        if k != key}
                if oracle.verify(rebuild(cand)):
                    current = cand
                    removed = True
                    break
        for key in sorted(current):
            if oracle.exhausted:
                break

            def sub_rebuild(sub, _key=key, _cur=current):
                inner = dict(_cur)
                inner[_key] = sub
                return rebuild(inner)

            current[key] = _minimize_value(current[key],
                                           sub_rebuild, oracle)
        return current
    if isinstance(value, list):
        items = _ddmin(value, rebuild, oracle)
        out: list = []
        for i, item in enumerate(items):
            if oracle.exhausted:
                out.extend(items[i:])
                break

            def sub_rebuild(sub, _i=i, _items=items, _out=out):
                # the verified whole carries the ALREADY-minimized
                # prefix — never an assembly that was not itself
                # the candidate under test
                cand = list(_out)
                cand.append(sub)
                cand.extend(_items[_i + 1:])
                return rebuild(cand)

            out.append(_minimize_value(item, sub_rebuild, oracle))
        return out
    for simpler in _simplifications(value):
        if oracle.exhausted:
            break
        if oracle.verify(rebuild(simpler)):
            return simpler
    return value


def minimize_input(minimal_input: dict, predicate, *,
                   max_calls: int = 96):
    """Shrink a counterexample's structured input under the
    caller's oracle (``predicate(input) -> bool`` — True means
    the input still reproduces THE SAME violation; build it with
    :func:`same_violation` over classifications). Returns
    ``(minimized_input, MinimizationReport)``. The honesty
    rules live here: the baseline is verified first (a
    non-reproducing input returns itself, flagged); the final
    result is belt-rechecked (a flaky oracle returns the
    ORIGINAL input, flagged — never a wrong witness); the
    budget stops shrinking but not the belt."""
    if not isinstance(minimal_input, dict):
        raise ValueError(
            "minimal_input must be a dict (SA6's structured-input "
            f"contract), got {type(minimal_input).__name__}")
    if not all(isinstance(k, str) for k in minimal_input):
        # a clear boundary here beats a deep '<' not supported
        # TypeError from sorted() mid-shrink on mixed-type keys
        raise ValueError(
            "minimal_input keys must all be strings (the JSON "
            "value space SA6's structured input lives in)")

    def _check_keys(obj, path: str) -> None:
        # RR33-37: the mixed-key guard covered TOP-LEVEL keys only —
        # {"payload": {1: "x", "a": "y"}} passed the door and raised
        # the unnamed deep TypeError from sorted() mid-shrink. Every
        # dict level is the JSON value space.
        if isinstance(obj, dict):
            for k, v in obj.items():
                if not isinstance(k, str):
                    raise ValueError(
                        f"{path} keys must all be strings at every "
                        "depth (the JSON value space SA6's structured "
                        f"input lives in); got {type(k).__name__}")
                _check_keys(v, f"{path}[{k!r}]")
        elif isinstance(obj, (list, tuple)):
            for i, v in enumerate(obj):
                _check_keys(v, f"{path}[{i}]")

    _check_keys(minimal_input, "minimal_input")
    oracle = _Oracle(predicate, max_calls)
    original = copy.deepcopy(minimal_input)
    if not oracle.verify(original, force=True):
        return original, MinimizationReport(
            original_size=_size(original),
            minimized_size=_size(original),
            predicate_calls=oracle.calls,
            baseline_reproduced=False,
            final_recheck_passed=False)
    minimized = _minimize_value(minimal_input, lambda w: w, oracle)
    recheck = oracle.verify(minimized, force=True, fresh=True)
    if not recheck:
        # a flaky oracle: whatever was accepted during the shrink
        # no longer reproduces — the honest fallback is the input
        # the caller brought (it was verified at entry)
        return original, MinimizationReport(
            original_size=_size(original),
            minimized_size=_size(original),
            predicate_calls=oracle.calls,
            cache_hits=oracle.cache_hits,
            budget_exhausted=oracle.exhausted,
            baseline_reproduced=True,
            final_recheck_passed=False)
    return minimized, MinimizationReport(
        original_size=_size(original),
        minimized_size=_size(minimized),
        predicate_calls=oracle.calls,
        cache_hits=oracle.cache_hits,
        budget_exhausted=oracle.exhausted,
        baseline_reproduced=True,
        final_recheck_passed=True)


def minimize_counterexample(cx, predicate, *, max_calls: int = 96):
    """The registration's own consumer seam: a counterexample
    shrinks BEFORE it reaches a model or the evidence store.
    Returns ``(minimized_cx, MinimizationReport)`` — a NEW
    Counterexample (frozen; dataclasses.replace) carrying the
    minimized minimal_input, or the original when the oracle is
    flaky or the baseline does not reproduce (the report names
    it). The counterexample_id is UNCHANGED by design: the id
    hashes the violation (probe + class + divergent pair +
    obligations), not the reproducer — the re-minimized witness
    is the SAME violation SA12's set must recognize, just
    smaller.

    THE REPRODUCER FLOOR (the M9-chain probe's find): the
    shrink shrinks the NOISE around the reproducer, never the
    reproducer itself — minimal_input's command/cwd_rel (the
    reproducer SA11's gate requires) are held out of the
    shrinkable space and merged into every candidate the
    predicate sees, so even a sloppy always-true predicate
    cannot eat the seam between SA6's default and SA11's
    requirement."""
    from capybase.counterexample import Counterexample
    if not isinstance(cx, Counterexample):
        raise ValueError(
            "minimize_counterexample requires a Counterexample, "
            f"got {type(cx).__name__}")
    reproducer = {key: cx.minimal_input[key]
                  for key in ("command", "cwd_rel")
                  if key in cx.minimal_input}
    noise = {key: value for key, value
             in cx.minimal_input.items()
             if key not in reproducer}

    def with_reproducer(candidate: dict):
        return predicate({**reproducer, **candidate})

    minimized_noise, report = minimize_input(
        noise, with_reproducer, max_calls=max_calls)
    minimized = {**minimized_noise, **reproducer}
    if minimized == cx.minimal_input:
        return cx, report
    # RR20-64: stamp the SHRUNK reproducer's own fingerprint — the
    # CEGIS rerun guard compares against it (the probe's fingerprint
    # names the ORIGINAL command and a legitimately-shrunk reproducer
    # never matches it; without a stamp the rerun could not verify a
    # shrunk witness at all).
    from capybase.semantic_assurance import _input_fingerprint
    _cmd = minimized.get("command")
    if isinstance(_cmd, (list, tuple)):
        minimized["input_fingerprint"] = _input_fingerprint(
            list(_cmd), str(minimized.get("cwd_rel", "")))
    return replace(cx, minimal_input=minimized), report


def same_violation(baseline: BehaviorClassification):
    """The shrink invariant as a predicate over classifications:
    the SAME class, the SAME derived expectation, and the SAME
    candidate divergence — not merely any failure. A minimized
    input that flips to a different violation has minimized a
    different bug; this predicate refuses it. The SA11 wiring
    composes it: input -> run_behavior_probe -> classify_behavior
    -> this predicate."""
    # RR15-29: explicit-None-safe (dict.get's default only fires
    # on ABSENT keys; a null "normalized" crashed the minimizer)
    base_candidate = ((baseline.witness or {}).get(
        "normalized") or {}).get("candidate", "")

    def matches(other: BehaviorClassification) -> bool:
        if other.classification is not baseline.classification:
            return False
        if other.candidate_preserved is not False:
            return False
        if other.expected != baseline.expected:
            return False
        other_candidate = ((other.witness or {}).get(
            "normalized") or {}).get("candidate", "")
        return other_candidate == base_candidate

    return matches
