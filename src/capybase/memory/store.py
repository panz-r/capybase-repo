"""Experience store: the labeled corpus behind RAG and calibration.

The journal records every resolution attempt as artifacts, but it does not
distinguish outcomes — an accepted merge and a rejected one look the same in
the raw JSONL. The ExperienceStore closes that gap: after each unit is
resolved or escalated, the orchestrator appends a labeled record here with the
outcome, the validator features, the risk score, and the full
HistoricalExample triple (base/current/replayed/resolved).

Accepted resolutions become positive examples (few-shot demonstrations +
LoRA training data). Rejected/escalated ones become negative labels for
calibration. The store is append-only JSONL, keyed by (path, session).

THE NAME COLLISION, DOCUMENTED (S29-313e's CX3): there are exactly TWO
ExperienceStore classes, and the division is by SIDE — this one is the
RESOLUTION-side memory (whole labeled merge outcomes: RAG prompts,
calibration labels, risk features; the exact-reuse/risk era). The other,
``capybase.experience.ExperienceStore``, is the REPAIR-side flywheel
(P73: one record per causally-verified repair, mined by P74 into promoted
transformation rules). Different records, different consumers, different
provenance laws — the shared name is historical; both docstrings carry
this paragraph so the import site always disambiguates. The rename
decision (S29-313k): KEEP both — the collision has not bitten in review
or use (imports are module-qualified at every site); revisit only if a
call site ever needs BOTH in one scope.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterator

from capybase.conflict_model import HistoricalExample


@dataclass
class Experience:
    """One labeled resolution outcome, the unit of the memory corpus."""

    example: HistoricalExample
    outcome: str  # "accepted" | "rejected" | "escalated"
    language: str | None = None
    path: str = ""
    session_id: str = ""
    unit_id: str = ""
    validator_features: dict[str, Any] = field(default_factory=dict)
    risk_score: float | None = None
    retry_count: int = 0
    # History-aware features (#history step 6): compact signals about the
    # conflict's position in the replay sequence and future-commit relevance.
    # Populated by the orchestrator at record time when a RebasePlan is active;
    # empty for non-rebase sessions. Backward-compatible: old JSONL lines load
    # with an empty dict.
    history_features: dict[str, Any] = field(default_factory=dict)
    # Resolution provenance (#9 step 8): the explicit "how was this resolved?"
    # value stamped on the accepted candidate. Lets the metrics layer (#9) and
    # dry-run report (#10) slice the corpus by mechanism. Stamped from
    # ``accepted.provenance`` at record time; empty for old lines / escalated
    # outcomes with no accepted candidate.
    provenance: str = ""
    # Explainable-retrieval fields (#9 step 5): the region kind (function/class/
    # etc.) and a normalized conflict shape hash, so retrieval can surface "same
    # region kind" / "same conflict shape" reasons and exact reuse (#9 step 4)
    # can match prior resolutions structurally. Both empty for old lines.
    region_kind: str = ""
    conflict_shape: str = ""
    # Telemetry fields (feedback §5.1): structured per-task outcome signals for
    # future online-adaptation work. All default to safe values so old JSONL
    # lines load unchanged.
    parse_success: bool = True
    layout_used: str = ""       # the accepted candidate's prompt_version
    samples_used: int = 1       # how many samples were drawn (1 unless consensus)
    failure_mode: str = ""      # categorized failure type (json_escape/no_parse/timeout/wrong_merge/...)

    def to_dict(self) -> dict[str, Any]:
        return {
            "example": self.example.model_dump(),
            "outcome": self.outcome,
            "language": self.language,
            "path": self.path,
            "session_id": self.session_id,
            "unit_id": self.unit_id,
            "validator_features": self.validator_features,
            "risk_score": self.risk_score,
            "retry_count": self.retry_count,
            "history_features": self.history_features,
            "provenance": self.provenance,
            "region_kind": self.region_kind,
            "conflict_shape": self.conflict_shape,
            "parse_success": self.parse_success,
            "layout_used": self.layout_used,
            "samples_used": self.samples_used,
            "failure_mode": self.failure_mode,
        }

    #: RF-767/RR38-50: the closed outcome vocabulary — a label
    #: outside it is an UNREADABLE row (named, skipped), never a
    #: fabricated default (the old str(d.get("outcome", "accepted"))
    #: minted a POSITIVE few-shot from a drifted writer's missing
    #: field and coerced non-string labels into neither corpus).
    OUTCOME_VOCAB = ("accepted", "rejected", "escalated")

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Experience":
        outcome = d.get("outcome")
        if not isinstance(outcome, str) \
                or outcome not in cls.OUTCOME_VOCAB:
            raise ValueError(
                f"experience outcome must be one of "
                f"{cls.OUTCOME_VOCAB}, got {outcome!r}")
        # RR57-92: parse_success is a REAL boolean or the row is
        # unreadable — bool("false") coerced a drifted writer's string
        # to True (the silent-0/1 class the outcome vocabulary banned
        # at RR38-50).
        _ps = d.get("parse_success", True)
        if not isinstance(_ps, bool):
            raise ValueError(
                f"experience parse_success must be a bool, "
                f"got {type(_ps).__name__}")
        for label in ("provenance", "region_kind", "conflict_shape",
                      "layout_used", "failure_mode", "path",
                      "session_id", "unit_id", "language"):
            v = d.get(label)
            if v is not None and not isinstance(v, str):
                raise ValueError(
                    f"experience {label} must be a str, "
                    f"got {type(v).__name__}")
        return cls(
            example=HistoricalExample.model_validate(d["example"]),
            outcome=outcome,
            language=d.get("language"),
            path=str(d.get("path", "")),
            session_id=str(d.get("session_id", "")),
            unit_id=str(d.get("unit_id", "")),
            validator_features=dict(d.get("validator_features", {})),
            risk_score=d.get("risk_score"),
            retry_count=int(d.get("retry_count", 0)),
            history_features=dict(d.get("history_features", {})),
            provenance=str(d.get("provenance", "")),
            region_kind=str(d.get("region_kind", "")),
            conflict_shape=str(d.get("conflict_shape", "")),
            parse_success=_ps,
            layout_used=str(d.get("layout_used", "")),
            samples_used=int(d.get("samples_used", 1)),
            failure_mode=str(d.get("failure_mode", "")),
        )


class ExperienceStore:
    """Append-only JSONL corpus of labeled resolution outcomes.

    Records are written under ``store_path`` (default
    ``.rebase-agent/memory/experiences.jsonl`` — PER-REPO SHARED: the
    corpus is the point, every session of the repo appends to it). The
    store is intentionally simple — one JSON object per line — so it can
    be grepped and consumed by offline tooling without a database.
    **Not safe for concurrent writes from multiple processes** (no file
    lock): concurrent capybase sessions over one repo must serialize
    their writes through a single process, or pin distinct store paths
    — a torn mid-character append is a named-skip row (RR57-86), but
    two interleaved writers can lose rows whole (RR57-92: the guidance
    now states the default's real contract instead of contradicting
    it).
    """

    def __init__(self, store_path: str | Path) -> None:
        self.path = Path(store_path)

    def append(self, experience: Experience) -> None:
        """Append one labeled outcome. Creates parent dirs as needed."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            # RR61-06: ensure_ascii — the record rides the RR57-29 carrier
            # sides verbatim (a whole_file unit's base is the ENTIRE
            # file); ensure_ascii=False left each lone \udcXX raw and
            # the strict handle raised UnicodeEncodeError inside the
            # orchestrator's silent best-effort guard — the RAG corpus
            # lost the carrier class without a trace. The escapes
            # round-trip losslessly through the load barrier below.
            fh.write(json.dumps(experience.to_dict(),
                                ensure_ascii=True) + "\n")

    def patch_step_features(self, session_id: str, result: Any) -> int:
        """Backfill step-level ``tests_passed`` and per-outcome
        ``future_apply_probe_*`` verdicts onto experiences already
        appended for ``session_id`` during this step.

        Atomically rewrites the JSONL store (preserving non-matching and
        unreadable lines verbatim). Returns the count of patched rows.
        """
        if not self.path.is_file():
            return 0
        updates_by_unit: dict[str, dict[str, Any]] = {}
        step_tp = getattr(result, "tests_passed", None)
        for outcome in getattr(result, "outcomes", ()) or ():
            if getattr(outcome, "superseded", False):
                continue
            uid = getattr(getattr(outcome, "unit", None), "unit_id", "")
            if not uid:
                continue
            upd: dict[str, Any] = {}
            tp = (
                step_tp if step_tp is not None
                else getattr(outcome, "tests_passed", None)
            )
            if tp is not None:
                upd["tests_passed"] = bool(tp)
            fp_probed = getattr(outcome, "future_apply_probe_probed", None)
            if fp_probed is not None:
                upd["future_apply_probe_probed"] = bool(fp_probed)
            fp_applies = getattr(outcome, "future_apply_probe_applies", None)
            if fp_applies is not None:
                # the tri-state rides verbatim (applies None — the
                # inconclusive probe — stays None on the outcome and
                # never reads as a False verdict here)
                upd["future_apply_probe_applies"] = fp_applies
            if upd:
                updates_by_unit[uid] = upd
        if not updates_by_unit:
            return 0
        import os
        import time as _t
        raw_lines = self.path.read_bytes().splitlines(keepends=True)
        patched = 0
        out_lines: list[bytes] = []
        for raw_line in raw_lines:
            try:
                line = raw_line.decode("utf-8").strip()
                payload = json.loads(line) if line else None
            except (UnicodeDecodeError, json.JSONDecodeError):
                out_lines.append(raw_line)
                continue
            if (
                isinstance(payload, dict)
                and payload.get("session_id") == session_id
                and payload.get("unit_id") in updates_by_unit
            ):
                vf = dict(payload.get("validator_features") or {})
                vf.update(updates_by_unit[payload["unit_id"]])
                payload["validator_features"] = vf
                out_lines.append(
                    (json.dumps(payload, ensure_ascii=True) + "\n").encode(
                        "utf-8"
                    )
                )
                patched += 1
            else:
                out_lines.append(raw_line)
        if not patched:
            return 0
        tmp = self.path.with_name(
            f"{self.path.name}.{os.getpid()}.{_t.monotonic_ns()}.tmp"
        )
        try:
            # atomic_io's law: the content fsync rides the replace. A
            # namespace-atomic replace without it can graduate an
            # unflushed page-cache state — a power loss lands an empty
            # or garbage store under the real name.
            with open(tmp, "wb") as fh:
                fh.write(b"".join(out_lines))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        finally:
            # a failed write (ENOSPC) must not leave its partial tmp
            # for the next run to trip on
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass
        return patched

    def _rows(self) -> "Iterator[Experience | None]":
        """The load barrier: yields each parsed Experience, or None
        for an unreadable row (RR38-50: the skip is NAMED, never
        silent — and never FABRICATED: a drifted label row can never
        mint a default outcome into a corpus).

        RR24-02: a line can be VALID JSON and still not be a record —
        a log aggregator's array, a bare string/number/null — and
        from_dict's d[...] / d.get raised TypeError OUTSIDE the
        barrier (a single such line killed every retrieval); and
        1e400 parses straight to inf, where int(inf) raises
        OverflowError (ArithmeticError, not ValueError). A non-dict
        skips; the barrier carries the shapes a hostile corpus
        reaches. from_dict evaluates OUTSIDE any yield (an exception
        AT a yield would propagate to the consumer, not the barrier).
        """
        if not self.path.is_file():
            return
        # RR57-86: BYTES + per-line decode INSIDE the barrier — the
        # store writes ensure_ascii=True (ASCII-escaped CJK; the RR61-06
        # cure); a crash or
        # ENOSPC mid-append tears a line MID-CHARACTER, and the
        # UnicodeDecodeError raised at the TEXT iterator (outside the
        # try) crashed the ENTIRE corpus-load — accepted()/__len__/
        # count_unreadable/calibration's rejected() all raised, and
        # context_builder's per-build try converted it into silently
        # zero few-shot for the rest of the session. A torn byte is a
        # named-skip row like any other unreadable.
        with open(self.path, "rb") as fh:
            for raw_line in fh:
                try:
                    line = raw_line.decode("utf-8").strip()
                    if not line:
                        continue
                    payload = json.loads(line)
                    row = (Experience.from_dict(payload)
                           if isinstance(payload, dict) else None)
                except (UnicodeDecodeError, json.JSONDecodeError,
                        KeyError, ValueError, TypeError, OverflowError,
                        AttributeError):
                    row = None
                yield row

    def __iter__(self) -> Iterator[Experience]:
        """Yield every experience in the corpus (oldest first)."""
        for row in self._rows():
            if row is not None:
                yield row

    def count_unreadable(self) -> int:
        """RR38-50 (RF-767): rows the barrier skips — a DEDICATED
        pass (the store is re-iterated by every corpus consumer and
        list()'s length hint, so a shared mutable counter would
        double-count)."""
        return sum(1 for r in self._rows() if r is None)

    def __len__(self) -> int:
        return sum(1 for _ in self)

    def accepted(self) -> list[Experience]:
        """Positive examples: successful merges, usable as few-shot."""
        return [e for e in self if e.outcome == "accepted"]

    def rejected(self) -> list[Experience]:
        """Negative examples: failures, for calibration."""
        return [e for e in self if e.outcome in ("rejected", "escalated")]

    @classmethod
    def for_repo(cls, repo_root: str | Path, store_path: str) -> "ExperienceStore":
        """Resolve a store path relative to a repo root."""
        p = Path(store_path)
        if not p.is_absolute():
            p = Path(repo_root) / p
        return cls(p)
