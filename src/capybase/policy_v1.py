"""M10-11 (S29-255's registration): THE EMPIRICAL POLICY v1
LEARNER — smoothed per-context statistics per mechanism
(solve rate, progress rate, unique-contribution rate,
median/p90 cost) with HIERARCHICAL BACKOFF (sparse buckets
inherit their broader prior), producing a FROZEN, canonical
(byte-identical on relearn) snapshot the runtime may load
(M10-12's shadow).

THE SMOOTHING: a Beta(1,1) prior — a 1-success/1-attempt
mechanism estimates 2/3, NEVER certainty (the registration's
law). THE BACKOFF: a bucket with fewer than ``min_obs``
attempts inherits its parent's rate (mechanism+context ->
mechanism -> global), recorded as backoff_applied — a sparse
context never invents evidence. THE COST: median and p90 of
the row's wall_ms (plus model calls at a configurable
weight); the cost-aware ranking trades solve rate against
p90 cost when configured to prefer cheap near-equivalents.
"""

from __future__ import annotations

import json
from pathlib import Path

import json
import math as _math
import statistics

ALPHA = 1.0     # the Beta prior's pseudo-successes
BETA = 1.0      # ...and pseudo-failures
MIN_OBS = 5     # below this, the bucket inherits its parent


def _p90(values: list) -> float:
    if not values:
        return 0.0
    vs = sorted(values)
    k = max(0, min(len(vs) - 1,
                   int(round(0.9 * (len(vs) - 1)))))
    return float(vs[k])


def _context_bucket(row: dict) -> str:
    """v1's context key: the file-kind suffix beside the
    mechanism (the row's own features; no post-attempt
    fields)."""
    path = str(row.get("path") or "")
    # RR24-78: the extension lives in the FILENAME's last segment —
    # the whole-path rsplit read a dot in a DIRECTORY name
    # ('.github/workflows/Makefile' -> 'github/workflows/Makefile',
    # 'v1.2/Dockerfile' -> '2/Dockerfile'), fragmenting extensionless
    # files across per-path buckets.
    name = path.rsplit("/", 1)[-1]
    suffix = name.rsplit(".", 1)[-1] if "." in name else ""
    return suffix or "none"


def learn(rows: list) -> dict:
    """Fold the routing-dataset rows into the frozen snapshot:
    per (mechanism, context) stats with backoff to per-
    mechanism, then global. Canonical (sorted keys) — the
    same dataset relearns byte-identically."""
    # (mech, ctx) -> stats ; (mech,) -> stats ; global
    buckets: dict = {}
    mech_totals: dict = {}
    glob = {"n": 0, "solved": 0, "progressed": 0,
            "unique": 0, "walls": []}

    def _key(m, c):
        return f"{m}|{c}"

    for r in rows:
        mech = str(r.get("mechanism") or "")
        ctx = _context_bucket(r)
        solved = 1 if r.get("outcome") == "solved" else 0
        prog = 1 if (r.get("progress_delta") or 0) > 0 else 0
        uniq = 1 if r.get("contribution") == \
            "unique_contribution" else 0
        wall = r.get("wall_ms")
        # RR34-37: a row with a non-finite (or bool) wall is DROPPED
        # before the fold (the report's blueprint) — the replay twin
        # refuses a poisoned snapshot at cost weight and records
        # train_snapshot as its residual; the producer now never
        # poisons the artifact. Dropping the ROW (not just the wall)
        # keeps every stat coherent: a mechanism whose every wall is
        # poisoned has NO entry (rank falls to its honest backoff),
        # never a fake-zero p90. The count is named in the audit.
        _wall_ok = (isinstance(wall, (int, float))
                    and not isinstance(wall, bool)
                    and _math.isfinite(wall))
        if not _wall_ok:
            continue
        for k, store in ((_key(mech, ctx), buckets),
                         (mech, mech_totals), ("", None)):
            if store is None:
                glob["n"] += 1
                glob["solved"] += solved
                glob["progressed"] += prog
                glob["unique"] += uniq
                glob["walls"].append(wall)
                continue
            b = store.setdefault(k, {"n": 0, "solved": 0,
                                     "progressed": 0,
                                     "unique": 0, "walls": []})
            b["n"] += 1
            b["solved"] += solved
            b["progressed"] += prog
            b["unique"] += uniq
            b["walls"].append(wall)

    def _rates(n, solved):
        return (solved + ALPHA) / (n + ALPHA + BETA)

    glob_rate = _rates(glob["n"], glob["solved"])
    snapshot = {"mechanisms": {}, "global": {
        "n": glob["n"],
        "solve_rate": round(glob_rate, 6),
        "p90_wall_ms": _p90(glob["walls"])}}
    for mech, mt in sorted(mech_totals.items()):
        mech_rate = _rates(mt["n"], mt["solved"])
        entry = {
            "n": mt["n"],
            "solve_rate": round(mech_rate, 6),
            "progress_rate": round(
                (mt["progressed"] + ALPHA)
                / (mt["n"] + ALPHA + BETA), 6),
            "unique_rate": round(
                (mt["unique"] + ALPHA)
                / (mt["n"] + ALPHA + BETA), 6),
            "median_wall_ms": round(
                statistics.median(mt["walls"] or [0]), 3),
            "p90_wall_ms": _p90(mt["walls"]),
            "contexts": {},
        }
        for key, b in sorted(buckets.items()):
            m, c = key.split("|", 1)
            if m != mech:
                continue
            if b["n"] < MIN_OBS:
                # SPARSE: inherit the mechanism-level prior,
                # never invent evidence
                entry["contexts"][c] = {
                    "n": b["n"],
                    "solve_rate": entry["solve_rate"],
                    "backoff": "mechanism"}
                continue
            entry["contexts"][c] = {
                "n": b["n"],
                "solve_rate": round(
                    _rates(b["n"], b["solved"]), 6),
                "backoff": None}
        snapshot["mechanisms"][mech] = entry
    return snapshot


def render_snapshot(snapshot: dict) -> str:
    """The canonical serialization — byte-identical on
    relearn by construction."""
    return json.dumps(snapshot, sort_keys=True,
                      separators=(",", ":")) + "\n"


def rank(mechanisms: list, snapshot: dict, *,
         context: str | None = None,
         cost_weight: float = 0.0) -> list:
    """Order mechanisms by the snapshot: solve rate, minus the
    cost weight times the normalized p90 wall (a cheap
    near-equivalent can rank first when configured).

    RR20-32: with ``context`` (the file-suffix bucket learn() keyed
    its per-context rates by), the HIERARCHICAL BACKOFF finally acts
    at decision time — the context entry's own rate when it carries
    one (learn() already recorded the backoff-resolved value: a
    sparse bucket inherits the mechanism rate, so reading
    ``contexts[c]`` IS the (mechanism, context) -> mechanism ->
    global ladder); without a context entry the mechanism rate; the
    global rate only for unmeasured mechanisms. The old body erased
    the context tier entirely — a mechanism scoring 0.95 on rs and
    0.20 globally ranked off the 0.20 on every Rust conflict."""
    def _score(m):
        e = snapshot["mechanisms"].get(m)
        rate = snapshot["global"]["solve_rate"]
        if e:
            ctx_info = (e.get("contexts", {}).get(context)
                        if context else None)
            rate = (ctx_info["solve_rate"] if ctx_info
                    else e["solve_rate"])
        cost = e["p90_wall_ms"] if e else \
            snapshot["global"]["p90_wall_ms"]
        if cost_weight <= 0 or cost <= 0:
            return (rate, -cost)
        return (rate - cost_weight * (cost / 1000.0), -cost)
    return sorted(mechanisms, key=_score, reverse=True)


def merge_labeled(dataset_rows: list,
                  labeled_rows: list) -> list:
    """M10-12's first wiring (the S29-366b scope): the dataset
    rows JOINED with their contribution labels on
    (session_id, seq) — the learner's true input. Rows without
    a label join unlabeled (the learner degrades to the
    prior; never a crash)."""
    # REVIEW PASS (RR23-34 followup): the join key is LAYERED —
    # an int seq is the identity; else step_index (the same layer
    # the routing fold's row keys use for seq-less journals); a row
    # with NEITHER joins unlabeled (the docstring's own degrade-to-
    # prior law). The old flat (sid, seq) key collided every
    # seq-less row of a session at (sid, None) — after RR23-34
    # KEPT those rows, each one joined the session's LAST label.
    def _join_key(r):
        seq = r.get("seq")
        if isinstance(seq, int) and not isinstance(seq, bool):
            return (str(r.get("session_id")), "seq", seq)
        step = r.get("step")
        if isinstance(step, int) and not isinstance(step, bool):
            return (str(r.get("session_id")), "step", step)
        return None

    by_key = {}
    for r in labeled_rows:
        k = _join_key(r)
        if k is not None:
            by_key[k] = r
    merged = []
    for r in dataset_rows:
        k = _join_key(r)
        lab = by_key.get(k) if k is not None else None
        row = dict(r)
        if lab is not None:
            row["contribution"] = lab.get("contribution")
        merged.append(row)
    return merged


def train_snapshot(roots) -> "tuple[dict, dict]":
    """The training pipeline over retained journals: the
    dataset rows + the contribution labels -> the merged rows
    -> the frozen snapshot (plus the report for audit)."""
    from capybase.contribution_labels import fold_contributions
    from capybase.routing_dataset import fold_routing_dataset
    ds = fold_routing_dataset(list(roots))
    labels = fold_contributions(list(roots))
    merged = merge_labeled(ds["rows"], labels["rows"])
    # RR18-59 followup: the (session_id, seq) join now actually
    # matches (the routing fold's old ""-keyed rows never joined
    # the envelope-keyed labels), so attempts WITHOUT a final
    # result join carrying contribution="unknown" — the LABELS
    # fold's explicit no-attribution placeholder, not a label.
    # The audit counts REAL labels only.
    from capybase.contribution_labels import UNKNOWN as _UNK

    def _bad_wall(w):
        return not (isinstance(w, (int, float))
                    and not isinstance(w, bool)
                    and _math.isfinite(w))

    return learn(merged), {
        "rows": len(merged),
        "labeled": sum(1 for r in merged
                       if r.get("contribution") not in (None, _UNK)),
        # RR34-37: the walls learn() EXCLUDED (the replay twin's
        # trained_nonfinite_costs, produced now — the shipped
        # artifact can no longer be born poisoned).
        "trained_nonfinite_costs": sum(
            1 for r in merged if _bad_wall(r.get("wall_ms"))),
        "sessions": ds["sessions"],
        # NAMED, never summed: both folds scan the SAME
        # journals and each counts unreadable LINES — a sum
        # would report one physical garbled line twice (the
        # review's second find)
        "dataset_unreadable": ds["unreadable"],
        "labels_unreadable": labels["unreadable"]}


#: M11-2: the SHIPPED, VERSIONED policy artifact — the default
#: policy source, a property of the code (zero environment). The
#: experiment override (CAPYBASE_POLICY_V1_SNAPSHOT / the config
#: path) loads a RAW snapshot; the shipped artifact carries an
#: envelope whose identity the load event stamps (version, name,
#: provenance, sha).
#: S30-137: THE EVAL-TRAINED BASELINE — the CURRENT DEFAULT and
#: the ONLY shipped artifact. The doctrine (the user's): users
#: do not train policies; an eval trains one and it ships as
#: the default. This is the m10 harvest's v2-trained snapshot
#: (18,081 observations; strictly dominating the retired v1's
#: 1,039 — same 13 mechanisms, order-only: it feeds the learned
#: ROUTER, the shadow's alternative ranking, and the S31-C1 post-stop
#: spend gate — orchestrator._post_stop_spend_gate reads this
#: portfolio's per-context solve_rate to decide whether the post-stop
#: model round is spent).
#: The v1 shipped artifact is RETIRED (no fallback leg: the real
#: fallback is the graceful degrade to the unlearned order,
#: journaled — a missing/corrupt baseline degrades, never
#: crashes; there is no reason to fall back to a WORSE prior).
BASELINE_V2_PATH = Path(__file__).parent / "policy_baseline_v2.json"


def load_shipped_snapshot():
    """M11-2: load the shipped policy artifact.

    Returns ``(snapshot | None, meta)`` — the INNER snapshot (the
    plain v1 shape the ranker and ``_v1_snapshot_ok`` consume) and
    the identity meta the load event stamps (source=shipped,
    artifact_version, artifact_name, provenance, and the sha256 of
    the file BYTES — the same derivation harvest_freeze uses, so the
    journal's stamp and the freeze machinery's record agree). Best-
    effort: any failure returns None with the reason in the meta
    (the degradation tier's world)."""
    import hashlib
    try:
        raw = BASELINE_V2_PATH.read_bytes()
        envelope = json.loads(raw)
        snap = envelope.get("snapshot")
        if not isinstance(snap, dict):
            return None, {"source": "shipped", "loaded": False,
                          "reason": "no snapshot in the envelope"}
        return snap, {
            "source": "shipped", "loaded": True,
            "artifact_version": envelope.get("artifact_version"),
            "artifact_name": envelope.get("artifact_name"),
            "provenance": str(envelope.get("provenance", ""))[:200],
            "sha": hashlib.sha256(raw).hexdigest(),
        }
    except Exception as exc:  # noqa: BLE001 — degrade to no-v1
        return None, {"source": "shipped", "loaded": False,
                      "reason": f"{type(exc).__name__}: {exc}"[:120]}
