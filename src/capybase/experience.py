"""P73 (S29-253's M6-F): the repair EXPERIENCE store — every
successful repair yields RepairProblem + RepairPlan + evidence +
validation outcome, stored with provenance. Today's model repair
becomes tomorrow's deterministic mechanism (P74's miner reads these
stores); the store is the raw material, the miner is the learner.

THE PROVENANCE LADDER (the draft's four, verbatim):
DETERMINISTIC_PROVEN — the plan was deterministic and the causal
re-gate proved it; MODEL_PLAN_CAUSALLY_VERIFIED — the model produced
the plan and the causal re-gate proved it; HUMAN_ACCEPTED and
POST_MERGE_CI_CONFIRMED are LATER-STAGE upgrades (a human or the
post-merge CI confirms a repair that shipped) — v1 writes only the
first two; the upgrade path belongs to the harvest/CI flow.

THE STORE IS JSONL, APPEND-ONLY, SCHEMA-VERSIONED: one record per
successful repair, tolerant readers (a corrupt line skips, never
fails — experience must never be worth breaking a run over).

THE NAME COLLISION, DOCUMENTED (S29-313e's CX3): there are exactly TWO
ExperienceStore classes, and the division is by SIDE — this one is the
REPAIR-side flywheel (causally-verified repairs mined into promoted
transformation rules; CX2's load_aggregate is its corpus reader). The
other, ``capybase.memory.store.ExperienceStore``, is the RESOLUTION-
side memory (whole labeled merge outcomes for RAG prompts,
calibration labels, and risk features). Different records, different
consumers, different provenance laws — the shared name is historical;
both docstrings carry this paragraph so the import site always
disambiguates. The rename decision (S29-313k): KEEP both — the
collision has not bitten in review or use (imports are
module-qualified at every site); revisit only if a call site ever
needs BOTH in one scope."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
import re

PROVENANCE_DETERMINISTIC_PROVEN = "DETERMINISTIC_PROVEN"
PROVENANCE_MODEL_PLAN_CAUSALLY_VERIFIED = "MODEL_PLAN_CAUSALLY_VERIFIED"
PROVENANCE_HUMAN_ACCEPTED = "HUMAN_ACCEPTED"
PROVENANCE_POST_MERGE_CI_CONFIRMED = "POST_MERGE_CI_CONFIRMED"

PROVENANCES = (
    PROVENANCE_DETERMINISTIC_PROVEN,
    PROVENANCE_MODEL_PLAN_CAUSALLY_VERIFIED,
    PROVENANCE_HUMAN_ACCEPTED,
    PROVENANCE_POST_MERGE_CI_CONFIRMED,
)

SCHEMA_VERSION = 1


@dataclass
class RepairExperience:
    """One successful repair's full account — the problem, the plan,
    the evidence, the outcome, the provenance. SHAPES not contents:
    the rewrites pairs are the raw material P74 normalizes into
    patterns; file contents are never stored."""

    provenance: str
    problem_keys: tuple[str, ...]
    problem_evidence: tuple[str, ...]
    plan_id: str
    plan_origin: str
    mechanisms: tuple[str, ...]
    files: tuple[str, ...]
    rewrites: tuple[tuple[str, str], ...]
    rounds: int
    # Two identities, two names. ``candidate_fingerprint`` is the content
    # hash of the candidate texts (the causal repair's record); the
    # replay-planner's record is about the stopped commit, and carries its
    # OID under its own name. One field for both made a join of the two
    # answers garbage.
    candidate_fingerprint: str = ""
    stopped_oid: str = ""
    created_at: str = ""
    schema_version: int = SCHEMA_VERSION
    obligations: tuple[str, ...] = field(default_factory=tuple)

    def __post_init__(self):
        if not self.created_at:
            self.created_at = datetime.now(timezone.utc).isoformat(
                timespec="seconds")

    def to_dict(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "provenance": self.provenance,
            "problem": {"keys": list(self.problem_keys),
                        "evidence": list(self.problem_evidence)},
            "plan": {"plan_id": self.plan_id,
                     "origin": self.plan_origin,
                     "mechanisms": list(self.mechanisms),
                     "files": list(self.files),
                     "rewrites": [list(pair) for pair in self.rewrites],
                     "evidence_obligations": list(self.obligations)},
            "outcome": {"rounds": self.rounds,
                        "candidate_fingerprint":
                            self.candidate_fingerprint,
                        "stopped_oid": self.stopped_oid},
            "created_at": self.created_at,
        }

    @classmethod
    def from_replay_plan(cls, plan, *, stopped_oid: str = "",
                         provider: str = "") -> "RepairExperience":
        """RP14 (M8-L): the planner's ACCEPTED replay as a
        structured example — the deterministic side of the
        provenance ladder (no model participated in the rescue);
        the plan_id is the ReplayPlan's own; the rewrites carry the
        TRANSFORMED pairs (P74's miner input — empty for pure
        transports, honestly); the obligations ride for the
        flywheel's later mining; and the provider axis names the
        run's profile. P74's miner consumes the store UNCHANGED
        (from_dict's acceptance bar admits the shape)."""

        pairs: list[tuple[str, str]] = []
        # RR25-09: the mechanism is collected ALONGSIDE its pair.
        # The old idiom was the causal record's twin — but that
        # twin walks PlannedEdit (which carries .rewrites per
        # operation); ReplayOperation has no such attribute, so
        # getattr(op, "rewrites", ()) was ALWAYS () and the
        # per-pair generator never fired: mechanisms fell back to
        # the per-operation census, and a plan mixing a transport
        # with a transform zipped the pair onto the WRONG via in
        # mine_patterns.
        pair_mechs: list[str] = []
        for op in plan.operations:
            # RR29-23: rsplit at the LAST arrow — the lazy first-arrow
            # split tore C++/Rust call forms containing arrows
            # (transform:ptr->get()->ptr.get() recovered
            # ("ptr", "get()->ptr.get()")); three identical sessions
            # mined a bogus rule one rail from rewriting ptr to
            # get()->ptr.get() everywhere it matched. The display
            # string is not an injective wire format; last-arrow is
            # the conservative reading (new symbols rarely contain
            # arrows — and a first-arrow old form still round-trips
            # when no arrow follows).
            m = re.match(r"^(?:transform|registry):(.+)$", op.via)
            if m and "->" in m.group(1):
                old_sym, _, new_sym = m.group(1).rpartition("->")
                pairs.append((old_sym, new_sym))
                pair_mechs.append(op.via)
        reasons = {r.obligation_id: r.reason
                   for r in plan.residuals}
        evidence = [f"provider: {provider}"] if provider else []
        evidence.extend(f"{oid}: {reason}"
                        for oid, reason in sorted(reasons.items()))
        return cls(
            provenance=PROVENANCE_DETERMINISTIC_PROVEN,
            problem_keys=tuple(sorted(plan.obligation_states)),
            problem_evidence=tuple(evidence[:8]),
            plan_id=plan.plan_id,
            plan_origin="replay-planner",
            # RR12-54: mechanisms align PER PAIR (see the causal
            # record's twin) — the miner's zip must never misattribute.
            rewrites=tuple(pairs),
            mechanisms=(tuple(pair_mechs) if pair_mechs else tuple(
                op.via for op in plan.operations)),
            files=tuple(sorted({op.file for op
                                in plan.operations})),
            rounds=0,          # discharged pre-resolver — no rounds
            stopped_oid=stopped_oid,
            obligations=tuple(sorted(plan.obligation_states)))

    @classmethod
    def from_dict(cls, d: dict) -> "RepairExperience | None":
        # RR22-38: a valid-JSON non-dict line (42, "corrupt", [1,2])
        # reached d.get() and raised AttributeError straight through
        # the narrow guard — the tolerant reader's forbidden outcome.
        if not isinstance(d, dict):
            return None
        try:
            problem = d.get("problem") or {}
            plan = d.get("plan") or {}
            outcome = d.get("outcome") or {}
            # a record is an EXPERIENCE only with a KNOWN provenance
            # AND a plan — anything less is junk (tolerant != accepting)
            if d.get("provenance") not in PROVENANCES or \
                    not plan.get("plan_id"):
                return None
            # RR38-77: SHAPE walls (the RR35-21 refusal, applied to
            # shapes) — a scalar string ITERATES per character
            # (`"rewrites": ["old_sym"]` minted a 7-tuple of single
            # characters, `problem_keys: "cache_evict"` an 11-tuple,
            # the same scalar-iterates shape at files/mechanisms/
            # obligations), and the fabricated structure loaded CLEAN
            # (the lockstep compares only LENGTHS — lengths match
            # here; the SHAPE is the lie) straight into the mining
            # flywheel's learner: one corrupt record minting a
            # garbage rewrite pattern with real support toward
            # promotion. Refuse, never fabricate — the raise rides
            # the narrow guard below (refused, like the lockstep).
            def _strict_list(v, what):
                if v is None or isinstance(v, (list, tuple)):
                    return tuple(v or ())
                raise ValueError(
                    f"{what} must be a list, got {type(v).__name__}")

            _keys = _strict_list(problem.get("keys"), "problem.keys")
            _ev = _strict_list(problem.get("evidence"),
                               "problem.evidence")
            _mechs = _strict_list(plan.get("mechanisms"),
                                  "plan.mechanisms")
            _files = _strict_list(plan.get("files"), "plan.files")
            _obls = _strict_list(plan.get("evidence_obligations"),
                                 "plan.evidence_obligations")
            _rw_raw = _strict_list(plan.get("rewrites"),
                                   "plan.rewrites")
            _rw = []
            for pair in _rw_raw:
                if not isinstance(pair, (list, tuple)) \
                        or len(pair) != 2:
                    raise ValueError(
                        "plan.rewrites entries must be 2-element "
                        "lists, got " + repr(pair)[:60])
                _rw.append(tuple(pair))
            _rw = tuple(_rw)
            # RR35-21: LOCKSTEP at the reader — RR25-09 made the
            # WRITER pair-aligned, but a pre-fix or corrupt record in
            # the append-only store (census-length mechanisms WITH
            # per-pair rewrites) loaded cleanly and the miner's zip
            # then truncated the tail or attached pairs to the WRONG
            # mechanism, misattributing evidence into the promotion
            # pipeline every session. The writer's own law (see
            # from_replay_plan): mechanisms align PER PAIR when
            # rewrites exist, and a zero-rewrite record legitimately
            # carries the per-operation census — the invariant is
            # rewrites-empty OR lengths equal. A mismatch is refused.
            if _rw and len(_mechs) != len(_rw):
                raise ValueError(
                    f"mechanisms/rewrites lockstep violated "
                    f"({len(_mechs)} vs {len(_rw)})")
            return cls(
                provenance=d["provenance"],
                problem_keys=_keys,
                problem_evidence=_ev,
                plan_id=str(plan.get("plan_id") or ""),
                plan_origin=str(plan.get("origin") or ""),
                mechanisms=_mechs,
                files=_files,
                rewrites=_rw,
                rounds=int(outcome.get("rounds") or 0),
                candidate_fingerprint=str(
                    outcome.get("candidate_fingerprint") or ""),
                # a record written before the two names split carries no
                # stopped_oid key: it loads with none, as before
                stopped_oid=str(outcome.get("stopped_oid") or ""),
                created_at=str(d.get("created_at") or ""),
                schema_version=int(d.get("schema_version")
                                   or SCHEMA_VERSION),
                obligations=_obls)
        except (KeyError, TypeError, ValueError, AttributeError):
            return None


class ExperienceStore:
    """Append-only JSONL, one record per successful repair."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        # RR38-87: the counted skip — sibling readers (policy_replay's
        # unreadable, the funnel's errors) COUNT; this store returned
        # survivors silently (support counts shrinking invisibly on
        # the corrupt-record class the module's own tolerance claims
        # to absorb). Reset by every load(); the last load's tally.
        self.unreadable = 0

    def append(self, experience: RepairExperience) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            # RR61-06: ensure_ascii — carrier plans/rewrites raised at the
            # strict handle inside the fail-open guards (journaled);
            # the P74 miner's records lost for the carrier class.
            fh.write(json.dumps(experience.to_dict(),
                                ensure_ascii=True) + "\n")

    def load(self) -> list[RepairExperience]:
        """Tolerant read: a corrupt line skips, never fails — and
        the skip COUNTS (self.unreadable). The tally is the last
        load's: every load resets it, a load that reads nothing too."""
        self.unreadable = 0
        if not self.path.exists():
            return []
        out: list[RepairExperience] = []
        # RR22-38: the read is raced (exists() then read_text() — a
        # concurrent rotation/sweep unlinks between them; the RR18-54
        # law every tolerant reader in this codebase carries).
        try:
            content = self.path.read_text(encoding="utf-8",
                                          errors="replace")
        except OSError:
            return []
        # RR37-42: the PHYSICAL axis — ensure_ascii=False emits raw
        # U+2028/U+2029 inside strings, splitlines() tore the
        # record mid-JSON and the tolerant skip hid it
        for line in content.split("\n"):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except json.JSONDecodeError:
                self.unreadable += 1
                continue
            exp = RepairExperience.from_dict(d)
            if exp is not None:
                out.append(exp)
            else:
                self.unreadable += 1
        return out

    @staticmethod
    def load_aggregate(sessions_root: Path | str) \
            -> list[RepairExperience]:
        """CX2: the CROSS-SESSION corpus — every sibling session's
        store under the sessions root, loaded in deterministic order
        and DEDUPED by (plan_id, rewrites): a session re-run or
        replayed records the same repair again, and support is
        EVIDENCE, not line count. This is the corpus P74's miner
        consumes (one session's file is an anecdote; the aggregate is
        the corpus)."""
        root = Path(sessions_root)
        if not root.is_dir():
            return []
        seen: set = set()
        out: list[RepairExperience] = []
        for session_dir in sorted(root.iterdir()):
            if not session_dir.is_dir():
                continue
            for rec in ExperienceStore(
                    session_dir / "experience.jsonl").load():
                # RR25-09: a zero-rewrite record's key was
                # (plan_id, ()) — plan_id alone decided, and two
                # DISTINCT pure-transport repairs sharing a plan
                # id (deterministic ids, freeform plans) silently
                # lost the second session's record. With rewrites
                # present the pair channel already discriminates;
                # without it, files + mechanisms carry the
                # record's identity (a true re-run shares those
                # too, so replay-dedup keeps its purpose).
                key = (rec.plan_id, rec.rewrites,
                       rec.files if not rec.rewrites else (),
                       rec.mechanisms if not rec.rewrites else ())
                if key in seen:
                    continue
                seen.add(key)
                out.append(rec)
        return out
