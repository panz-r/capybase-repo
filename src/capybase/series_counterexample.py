"""M13-11 (S30-62): THE SeriesCounterexample — a NON-CURRENT-
CORRECTNESS evidence class on the fabric: the later failure,
recorded where it happened and retrievable when the earlier
realization it implicates is reconsidered. (Distinct from the s29
CEGIS counterexample machinery in capybase/counterexample.py —
that one carries witness/reproducer evidence for SA6; this one
carries SERIES evidence for reconsideration.)

CONTENT: the originating commit (where the failure occurred), the
failure family (the caller's funnel vocabulary), the witness (root
diagnostics / residual / semantic witness), the implicated symbols
/ regions / obligations, the dependency path back to the earlier
commits (evidence-backed DEPENDENT edges, traced via the
attribution graph — CALLER-SUPPLIED: the trace names the earlier
endpoint only the caller knows; an UNTRACED failure implicates
nothing and refuses to record), and freshness fingerprints for
staleness checking at consumption.

THE MAY / MAY-NEVER LAW (structural): a counterexample MAY say
"this earlier locally valid realization led to a series dead end
under the observed path" — the statement is generated on every
record, never caller-composed. It may NEVER retroactively mark
that realization locally invalid or satisfy/override an earlier
replay obligation: the dataclass carries NO validity field and
the store exposes NO invalidate/satisfy/override method — the
vocabulary to do so does not exist (pinned on the public surface).

BOUNDED VIEWS for the five registered purposes (ranking, replay
planning, deterministic repair, CEGIS feedback, model context) —
each purpose its own projection with its own witness bound; model
context truncates hardest. An unrecognized purpose refuses. Model
context is the one purpose a product seat reads (the backward feed
puts its view in the model's context); the other four projections
have test callers only.

The counterexample id is content-addressed (deterministic);
re-recording the same content is idempotent.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

#: the view purposes (closed)
RANKING = "ranking"
REPLAY_PLANNING = "replay_planning"
REPAIR = "repair"
CEGIS = "cegis"
MODEL_CONTEXT = "model_context"

_PURPOSES = (RANKING, REPLAY_PLANNING, REPAIR, CEGIS, MODEL_CONTEXT)

#: per-purpose witness bounds (model context truncates hardest)
_VIEW_WITNESS_BOUNDS = {
    RANKING: 0,            # excluded — counts and family only
    REPLAY_PLANNING: 0,    # excluded — the path and fingerprints
    REPAIR: 2000,
    CEGIS: 2000,
    MODEL_CONTEXT: 400,
}

#: THE ALLOWED CLAIM — generated, never caller-composed
DEAD_END_STATEMENT = (
    "this earlier locally valid realization led to a series dead "
    "end under the observed path")


@dataclass
class SeriesCounterexample:
    """The later failure as series-level evidence."""

    originating_commit: str        # where the failure occurred
    failure_family: str            # the caller's funnel vocabulary
    witness: str                   # root diagnostics / residual /
                                   # semantic witness
    dependency_path: list = field(default_factory=list)
    # [(later, earlier, evidence), ...] — evidence-backed DEPENDENT
    # edges, traced back to the implicated earlier commits
    implicated_regions: list = field(default_factory=list)
    implicated_symbols: list = field(default_factory=list)
    fingerprints: dict = field(default_factory=dict)
    # e.g. {"origin_tree": <oid>, "path_heads": {...}}
    counterexample_id: str = ""
    statement: str = ""

    def finalize(self) -> "SeriesCounterexample":
        """Stamp the content-addressed id and the allowed claim."""
        # RR22-48: canonical order IN PLACE — the id sorted its preimage
        # (one line below) but the STORED lists kept arrival order, so
        # view_for's projections (MODEL_CONTEXT/REPAIR) and the
        # fabric's defensive copies carried set-iteration order:
        # identical runs, different prompts (KV-cache misses).
        self.implicated_regions = sorted(self.implicated_regions)
        self.implicated_symbols = sorted(self.implicated_symbols)
        # RR26-13: the edges sort IN PLACE too (the RR22-48 law's
        # missing member) — attribution walkers traverse parallel
        # causal branches in set-iteration order, and the verbatim
        # join hashed permuted walks of the SAME causal graph as
        # different counterexamples (dedup never fired)
        self.dependency_path = sorted(
            self.dependency_path,
            key=lambda edge: (
                str(edge[0]), str(edge[1]),
                "&".join(sorted(
                    [edge[2]] if isinstance(edge[2], str)
                    else [str(x) for x in edge[2]]))))
        # RF-696's framing statute: the top-level fields ride the
        # framed join — the bare '|' join let a boundary shift across
        # a field that itself carries '|' (the witness is a truncated
        # escalation reason, the family is caller vocabulary), two
        # distinct counterexamples rendered the same material and the
        # store kept the first.
        from capybase.replay_plan import _framed
        material = _framed(
            self.originating_commit, self.failure_family,
            self.witness,
            # RR15-49: canonical order — regions/symbols arrive from
            # sets and walkers in iteration order; the fingerprints
            # one line below sort for exactly this reason.
            ",".join(sorted(self.implicated_regions)),
            ",".join(sorted(self.implicated_symbols)),
            # RR18-24: the EDGE EVIDENCE rides the preimage — the
            # old discard (l, e, _) collided distinct counterexamples
            # that share a commit transition but prove DIFFERENT
            # causal failures (a type mismatch vs a dropped handler),
            # and the fabric's idempotent record silently dropped
            # every one after the first.
            "->".join(
                "{}->{}:{}".format(
                    l, e, "&".join(sorted(
                        [ev] if isinstance(ev, str)
                        else [str(x) for x in ev])))
                for l, e, ev in self.dependency_path),
            # RR16-35: RECURSIVE canonical order.
            # repr(sorted(items())) sorted the OUTER keys only — a
            # nested dict (path_heads: {path: head}) hashed in
            # insertion order, so equal content addressed differently
            # by build order and the "same content, same
            # counterexample" idempotency never fired for it.
            # json.dumps(sort_keys=True) sorts at EVERY level.
            json.dumps(self.fingerprints, sort_keys=True,
                       default=repr))
        from capybase.carrier import carrier_key
        self.counterexample_id = hashlib.sha256(
            carrier_key(material)).hexdigest()[:16]
        self.statement = DEAD_END_STATEMENT
        return self


class CounterexampleFabric:
    """The fabric seat: record where it happened, retrieve where it
    implicates. Exposes NO API that could invalidate a realization
    or satisfy/override a replay obligation — the vocabulary to do
    so does not exist here."""

    def __init__(self):
        self._all: list[SeriesCounterexample] = []
        self._by_id: dict = {}
        self._by_implicated: dict = {}

    def record(self, counterexample: SeriesCounterexample
               ) -> SeriesCounterexample:
        """Index the counterexample under every earlier commit its
        CALLER-SUPPLIED dependency path implicates. An UNTRACED
        counterexample (empty path) refuses: it implicates nothing
        and serves no reconsideration. The id and the statement are
        GENERATED — caller-supplied values refuse (a composed
        statement could violate the may-law; a spoofed id could
        silently collide). The store keeps a DEFENSIVE COPY: the
        caller's object may be mutated freely after recording
        without desynchronizing the index.

        RR16-35: re-recording the SAME (finalized) instance is the
        idempotency the class promises, not a spoof — record()
        finalizes in place, so the second call arrives stamped,
        re-derives its id from the content, and is answered by the
        dedup below (same content, same id, stored record returned).
        A presented id the content does not reproduce refuses (the
        anti-collision law) — no id short-circuits that
        re-derivation. The untraced refusal runs BEFORE finalize so
        a rejected record leaves the caller's instance unstamped and
        a corrected retry legal."""
        if counterexample.counterexample_id or counterexample.statement:
            # RR26-13: a PRE-FINALIZED or REHYDRATED instance (an
            # id stamped by finalize, a row restored from storage)
            # re-derives: the content hash must reproduce the
            # presented id — a spoofed or stale id still refuses
            # (the anti-collision law), the genuine one records
            fresh = SeriesCounterexample(
                originating_commit=counterexample.originating_commit,
                failure_family=counterexample.failure_family,
                witness=counterexample.witness,
                dependency_path=list(
                    counterexample.dependency_path),
                implicated_regions=list(
                    counterexample.implicated_regions),
                implicated_symbols=list(
                    counterexample.implicated_symbols),
                fingerprints=dict(counterexample.fingerprints)
            ).finalize()
            if fresh.counterexample_id != \
                    counterexample.counterexample_id:
                raise ValueError(
                    "the presented counterexample_id does not "
                    "match its content — supply the content only")
            counterexample = fresh
        if not counterexample.dependency_path:
            raise ValueError(
                "an untraced counterexample implicates nothing — "
                "the dependency path to the earlier realization is "
                "required at record time")
        ce = counterexample.finalize()
        existing = self._by_id.get(ce.counterexample_id)
        if existing is not None:
            return existing      # idempotent: same content, same
                                 # counterexample
        stored = SeriesCounterexample(
            originating_commit=ce.originating_commit,
            failure_family=ce.failure_family,
            witness=ce.witness,
            # RR14-26: the orchestrator's edge evidence is a single
            # formatted STRING ("dependent", "; ".join(...)) — the
            # blind list() cast shredded it into characters.
            dependency_path=[
                (l, e, [ev] if isinstance(ev, str) else list(ev))
                for l, e, ev in ce.dependency_path],
            implicated_regions=sorted(ce.implicated_regions),
            implicated_symbols=sorted(ce.implicated_symbols),
            fingerprints=dict(ce.fingerprints),
            counterexample_id=ce.counterexample_id,
            statement=ce.statement)
        self._all.append(stored)
        self._by_id[stored.counterexample_id] = stored
        # RR6-34: ONE entry per implicated SHA — a dependency path may
        # implicate the same earlier commit through several edges
        # (multi-transition witnesses), and duplicates inflated the
        # reconsideration tuple: double prompt context and double
        # penalty weighting for the SAME counterexample.
        _seen_earlier: set = set()
        for _, earlier, _ in stored.dependency_path:
            if earlier in _seen_earlier:
                continue
            _seen_earlier.add(earlier)
            self._by_implicated.setdefault(earlier, []).append(stored)
        return stored

    def for_reconsideration(self, item_sha: str) -> tuple:
        """THE AVAILABILITY LAW: the counterexamples available when
        this earlier item is reconsidered — exactly those whose
        dependency path implicates it."""
        return tuple(self._by_implicated.get(item_sha, ()))

    def view(self, counterexample: SeriesCounterexample,
             purpose: str) -> dict:
        """A BOUNDED view for one of the five registered purposes.

        Model context is the one a product seat reads (the backward
        feed); the other four have test callers only."""
        if purpose not in _PURPOSES:
            raise ValueError(
                f"unrecognized view purpose {purpose!r} "
                f"(closed set: {_PURPOSES})")
        bound = _VIEW_WITNESS_BOUNDS[purpose]
        view = {
            "purpose": purpose,
            "counterexample_id": counterexample.counterexample_id,
            "originating_commit": counterexample.originating_commit,
            "failure_family": counterexample.failure_family,
            "statement": counterexample.statement,
        }
        if purpose == RANKING:
            view["implicated_region_count"] = len(
                counterexample.implicated_regions)
            view["path_length"] = len(counterexample.dependency_path)
            return view
        if purpose == REPLAY_PLANNING:
            view["dependency_path"] = [
                (later, earlier) for later, earlier, _
                in counterexample.dependency_path]
            view["fingerprints"] = dict(counterexample.fingerprints)
            return view
        view["witness"] = counterexample.witness[:bound]
        view["implicated_regions"] = sorted(
            counterexample.implicated_regions)   # RR22-48 canonical
        view["implicated_symbols"] = sorted(
            counterexample.implicated_symbols)
        if purpose == MODEL_CONTEXT:
            view["truncated"] = len(counterexample.witness) > bound
        return view

    def all(self) -> tuple:
        return tuple(self._all)
