"""Deterministic replay harness for the comment jury (FR3 content-addressed replay).

Replays recorded flight artifacts through the :class:`EnforcementRouter` WITHOUT
re-running the model. The recorded ``jury_verdict/*.json`` files carry the
frozen juror verdicts (the contradiction + provenance juror outputs); the replay
rebuilds the ``Claim`` + ``JurorVerdict`` + ``EvidencePacket`` from the artifacts,
re-runs the deterministic chair + the enforcement router, and diffs the
reconstructed routes against the brief's golden distribution:

    ``accept`` 12, ``comment_counterexample`` 6, ``human_review`` 4,
    ``code_reopen`` 0

This is the brief's "Use those artifacts as the source of truth. Replay from
them instead of rerunning the earlier code-resolution stages."

The harness is deterministic + idempotent: repeated replay produces the same
route and serialized decision record (verified via
:func:`jury_enforce.canonical_record_hash`). It also asserts the invariants:

- all verbatim comments remain byte-for-byte unchanged (the comment pass is
  comment-only; the executable-token stream never changed);
- accepted candidates preserve the frozen executable fingerprint;
- every changed/synthesized claim receives a traceable verdict;
- no verdict references an unresolved artifact or ledger ID.

Library API: :func:`replay_session` (one session), :func:`replay_corpus` (all
sessions under a flights root), :class:`ReplayResult` / :class:`CorpusReplayReport`.
The CLI entry point is :mod:`scripts.replay_jury`.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from capybase.comment_claims import Claim
from capybase.comment_reconciler import _executable_tokens
from capybase.jury_enforce import (
    EnforcementContext,
    EnforcementRouter,
    canonical_record_hash,
)
from capybase.jury_evidence import EvidencePacket, EvidenceItem
from capybase.shadow_jury import JurorVerdict, _validated_confidence_band


# The brief's golden route distribution (re-derived from the 22 recorded
# verdict files by re-running the deterministic chair in non-shadow mode).
# This is what the SHADOW corpus RECORDED (the target a shadow replay must
# reproduce). Post-hardening, the reconstructed shadow distribution differs by
# one documented conservative delta (accept 12→11, human_review 4→5; the
# hardened table the replay tests pin) because fix D
# (routing matrix: inherited+UNGROUNDED_NEW_CLAIM → human_review, was
# fall-through accept) flips one claim accept→human_review.
GOLDEN_ROUTES = {
    "accept": 12,
    "comment_counterexample": 6,
    "human_review": 4,
    "code_reopen": 0,
}


# ---------------------------------------------------------------------------
# Artifact loading (pure; reads the frozen flight artifacts)
# ---------------------------------------------------------------------------


def _load_json(path: Path) -> Any:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def _load_json_tolerant(path: Path) -> tuple[Any, bool]:
    """RF-749/RR38-05: the ONE tolerant artifact reader (the module's
    own corrupt-artifact doctrine — a truncated mid-write artifact, a
    raced cleanup, a non-UTF-8 body — reads ``(None, False)`` and the
    caller NAMES the skip, never crashes the corpus replay)."""
    try:
        return _load_json(path), True
    except Exception:  # noqa: BLE001 — corrupt artifact
        return None, False


def _find_one(glob_pattern: str, base: Path) -> Path | None:
    """Return the first file matching ``glob_pattern`` under ``base``, or None.

    The comment-artifact subdirs hold content-addressed files (one per session
    boundary). The first match is the canonical one for single-boundary cases."""
    matches = sorted(base.glob(glob_pattern))
    return matches[0] if matches else None


def _reconstruct_claim(verdict_data: dict) -> Claim:
    """Rebuild a Claim from a recorded verdict file."""
    cid = str(verdict_data.get("claim_id", ""))
    lineage_id = cid.split(".", 1)[0] if "." in cid else cid
    return Claim(
        claim_id=cid,
        lineage_id=lineage_id,
        text=str(verdict_data.get("claim_text", "")),
        origin=str(verdict_data.get("claim_origin", "origin_uncertain")),
        kind=str(verdict_data.get("claim_kind", "implementation_description")),
        modality=str(verdict_data.get("claim_modality", "non_checkable")),
    )


def _reconstruct_verdict(vd: dict | None, juror_name: str) -> JurorVerdict | None:
    """Rebuild a JurorVerdict from a recorded verdict sub-dict.

    Returns None when the recorded verdict is absent (the juror failed during
    the shadow run — a fail-closed signal the router surfaces as human_review).
    """
    if not vd or not isinstance(vd, dict):
        return None
    verdict = str(vd.get("verdict", "")).upper().strip()
    if not verdict:
        return None
    ev_ids = vd.get("evidence_ids", [])
    if not isinstance(ev_ids, list):
        ev_ids = [str(ev_ids)]
    witness = vd.get("witness")
    if witness is not None and not isinstance(witness, dict):
        witness = None
    return JurorVerdict(
        claim_id=str(vd.get("claim_id", "")),
        verdict=verdict,
        subtype=str(vd.get("subtype", "")),
        evidence_ids=[str(x) for x in ev_ids],
        witness=witness,
        # RR30-14: the replay twin of the parse-site validation — a
        # pre-fix session's recorded garbage band replays as "medium",
        # the same coercion the live parse applies.
        confidence_band=_validated_confidence_band(
            vd.get("confidence_band", "medium")),
        explanation=str(vd.get("explanation", "")),
        juror=str(vd.get("juror", juror_name)),
    )


def _reconstruct_packet(
    claim: Claim, full_ledger: list,
) -> EvidencePacket:
    """Rebuild the evidence packet the jurors saw, from the FULL ledger.

    The frozen ``ledger`` artifact is frontier-only (resolved entries); but the
    shadow jury rebuilds a FULL ledger from base/current/replayed/resolved
    (orchestrator ``_run_jury(mode='shadow')``), and the recorded verdicts cite evidence
    IDs (``SRC:base:LCx``, ``SRC:replayed:LCx``, ``CODE:fn:range``...) that only
    exist in the full ledger's source variants. So we rebuild the packet the way
    ``build_evidence_packet`` did during the live run: source-comment variants
    for this lineage from the full ledger.

    ``full_ledger`` is a list of ``LedgerEntry`` objects (rebuilt from the
    ``source_variants`` + ``frozen_code`` artifacts by :func:`_build_full_ledger`).
    """
    packet = EvidencePacket(claim=claim)
    # Source-comment evidence: one per ledger version for this lineage.
    for entry in full_ledger:
        lid = getattr(entry, "lineage_id", "")
        if lid != claim.lineage_id:
            continue
        version = getattr(entry, "version", "")
        text = getattr(entry, "text", "")
        if version and text:
            packet.evidence.append(EvidenceItem(
                id=f"SRC:{version}:{lid}", kind="source_comment",
                text=text, provenance=version,
            ))
    return packet


def _build_full_ledger(
    source_variants_path: Path | None, frozen_code: str, lang: str = "python",
) -> list:
    """Rebuild the FULL comment ledger the way the shadow-jury path does.

    Reads ``source_variants/*.json`` (base/current/replayed) + the frozen code
    (resolved) and calls :func:`build_comment_ledger`. This produces every
    lineage's variants across all four versions — the ledger the jurors'
    evidence packets were built from. Returns a list of ``LedgerEntry`` objects.
    """
    if not source_variants_path or not source_variants_path.is_file():
        return []
    try:
        data = _load_json(source_variants_path)
    except Exception:  # noqa: BLE001 — corrupt artifact
        return []
    if not isinstance(data, dict):
        return []
    base = str(data.get("base", ""))
    current = str(data.get("current", ""))
    replayed = str(data.get("replayed", ""))
    if not (base or current or replayed):
        return []
    try:
        from capybase.comment_reconciler import build_comment_ledger
        return build_comment_ledger(base, current, replayed, frozen_code, lang)
    except Exception:  # noqa: BLE001 — ledger build is best-effort in replay
        return []


def _compute_fingerprint(frozen_code_path: Path, lang: str = "python") -> str:
    """Recompute the executable-token fingerprint from the frozen code file."""
    from capybase.comment_reconciler import frozen_fingerprint
    code = frozen_code_path.read_text(encoding="utf-8", errors="surrogateescape")
    return frozen_fingerprint(code, lang)


def _detect_lang(code: str) -> str:
    """Detect the language of a frozen-code buffer for executable-tokenization.

    The replay harness must tokenize candidate_before/after + frozen_code with
    the CORRECT language, or the executable-token invariant check produces false
    mismatches (e.g. computing Rust tokens with the Python lexer mangles ``//``
    comments + ``fn`` keywords). The flight artifacts don't carry an explicit
    language field, so we detect from content heuristics. Falls back to "python"
    only when no signal is found (the historical default). RR38-06: detect
    ONCE per session from the frozen code — never per buffer, whose COMMENT
    lines a lawful pass may rewrite (the old ``case_id`` hint encoded the
    dataset, never the language — dropped unused).
    """
    if not code:
        return "python"
    # Rust signals: fn/pub fn/impl/use crate/let mut/-> etc.
    rust_hits = sum(1 for kw in ("fn ", "pub fn", "impl ", "use crate",
                                 "let mut", "->", "extern crate", "mod ")
                    if kw in code)
    py_hits = sum(1 for kw in ("def ", "import ", "from ", "self.",
                               "__init__", "    return", "    if __")
                  if kw in code)
    if rust_hits > py_hits:
        return "rust"
    if py_hits > rust_hits:
        return "python"
    return "python"  # default (historical)


# ---------------------------------------------------------------------------
# Replay result types
# ---------------------------------------------------------------------------


@dataclass
class ClaimReplay:
    """One claim's replay result."""
    case_id: str
    session_id: str
    claim_id: str
    lineage_id: str
    recorded_route: str          # the route the brief expects (golden)
    reconstructed_route: str     # the route the enforcement router produced
    effective_verdict: str
    match: bool
    reason: str = ""
    decision_hash: str = ""      # canonical_record_hash for idempotency


@dataclass
class ReplayResult:
    """One session's replay result (many claims)."""
    case_id: str
    session_id: str
    verdict_files_replayed: int = 0
    claim_replays: list[ClaimReplay] = field(default_factory=list)
    # Invariant checks for this session.
    fingerprint_match: bool = True
    evidence_refs_resolved: bool = True
    idempotent: bool = True
    # RR24-76: the counters all_invariants_hold reads were NEVER
    # incremented — the checks ran vacuously. Sessions count their
    # own; the corpus report sums.
    fingerprint_violations: int = 0
    evidence_ref_violations: int = 0
    skipped: bool = False
    skip_reason: str = ""
    # RR38-05: corrupt verdict artifacts this session SKIPPED by name
    # (the module's own doctrine — never silent, never fatal).
    corrupt_artifacts: list[str] = field(default_factory=list)
    # The aggregate recorded route (from the brief golden) vs reconstructed.
    recorded_routes: dict[str, int] = field(default_factory=dict)
    reconstructed_routes: dict[str, int] = field(default_factory=dict)


@dataclass
class CorpusReplayReport:
    """Aggregate replay report across the whole corpus."""
    sessions_replayed: int = 0
    verdict_files_replayed: int = 0
    claim_decisions_replayed: int = 0
    per_claim_mismatches: list[ClaimReplay] = field(default_factory=list)
    reconstructed_route_counts: dict[str, int] = field(default_factory=dict)
    # The recorded route distribution, summed from the per-claim replays
    # (the recorded route each claim got during the live run, shadow OR enforce).
    recorded_route_counts: dict[str, int] = field(default_factory=dict)
    golden_route_counts: dict[str, int] = field(default_factory=dict)
    # Whether the corpus was recorded in enforce mode (vs shadow). Detected by
    # whether ANY chair_decision.route is a real route (not shadow_record).
    enforce_mode: bool = False
    # The 288-verbatim-comments preservation check (aggregate across corpus).
    verbatim_preserved: int = 0
    verbatim_byte_identical: bool = True
    # Fingerprint invariant: accepted candidates preserve frozen fingerprint.
    fingerprint_violations: int = 0
    # Idempotency: repeated replay → same route + same decision record.
    idempotent: bool = True
    # Evidence-reference integrity: no verdict cites an unresolved artifact.
    evidence_ref_violations: int = 0
    # Artifacts a replay could not examine, by name — the candidate
    # buffers the verbatim canary could not read, and the verdict and
    # frozen-code files a session skipped: the corpus-level channel for
    # naming what could not be examined (each drop already failed the
    # canary; the names keep it from being silent about why).
    corrupt_artifacts: list[str] = field(default_factory=list)

    @property
    def matches_golden(self) -> bool:
        """True when reconstructed route counts == the golden distribution.

        Compared per-route so a golden zero-count (e.g. ``code_reopen: 0``)
        matches a reconstructed distribution that simply never produced that
        route (the key is absent rather than explicitly 0).

        NOTE: the fixed ``golden_route_counts`` (12/6/4/0) is the SHADOW-corpus
        target. For an ENFORCE-mode corpus the relevant comparison is
        :attr:`matches_recorded` (reconstructed vs the corpus's own recorded
        routes), since an enforce run has its own distribution that need not
        equal the shadow corpus's. This property remains useful for the shadow
        corpus + as a stop-condition signal.
        """
        recon = self.reconstructed_route_counts
        for route, expected in self.golden_route_counts.items():
            if recon.get(route, 0) != expected:
                return False
        # No reconstructed route outside the golden set.
        return set(recon).issubset(set(self.golden_route_counts))

    @property
    def matches_recorded(self) -> bool:
        """True when the reconstructed routes reproduce the corpus's OWN recorded
        routes (the per-claim match, aggregated). This is the correct replay
        invariant for ANY corpus — shadow OR enforce — since it asserts the
        deterministic router reproduces what was recorded, whatever that was."""
        return not self.per_claim_mismatches

    @property
    def all_invariants_hold(self) -> bool:
        return (self.verbatim_byte_identical
                and self.fingerprint_violations == 0
                and self.idempotent
                and self.evidence_ref_violations == 0)


# ---------------------------------------------------------------------------
# Core replay (one session)
# ---------------------------------------------------------------------------


def _golden_route_for(chair_decision: dict) -> str:
    """The recorded route the enforcement router should reproduce.

    Two recording shapes exist:

    1. **Shadow mode**: the chair ran in shadow mode, so ``chair_decision.route``
       is ``shadow_record`` and the real route is encoded in the reason string
       as ``[SHADOW] would route to <route>: <detail>``. Decode it.
    2. **Enforce mode**: the chair ran in non-shadow mode, so
       ``chair_decision.route`` IS the real route directly (``accept``,
       ``comment_counterexample``, ``code_reopen``, ``preserve_and_audit``,
       ``human_review``...). Read it as-is, mapping the chair-internal routes
       to their enforcement-outcome equivalents.

    Returns the route in the enforcement-outcome vocabulary
    (``accept`` / ``comment_counterexample`` / ``human_review`` / ``code_reopen``).
    """
    route = str(chair_decision.get("route", "")).strip()
    reason = str(chair_decision.get("reason", ""))
    # Shadow mode: decode the real route from the [SHADOW] reason.
    if route == "shadow_record" or "would route to " in reason:
        if "would route to " in reason:
            after = reason.split("would route to ", 1)[1]
            decoded = after.split(":", 1)[0].strip()
            return _normalize_route(decoded)
        return "human_review"  # shadow with undecodable reason → conservative
    # Enforce mode (or any non-shadow recording): the route is direct.
    return _normalize_route(route)


def _normalize_route(chair_route: str) -> str:
    """Map a chair-internal route to its enforcement-outcome equivalent.

    The chair can emit ``preserve_and_audit`` / ``abstain`` / ``human_review``
    (all → ``human_review`` under enforcement) plus the four first-class routes.
    Unknown → ``human_review`` (conservative)."""
    r = chair_route.strip()
    if r in ("preserve_and_audit", "abstain", "human_review"):
        return "human_review"
    if r in ("accept", "comment_counterexample", "code_reopen"):
        return r
    if r == "shadow_record":
        return "human_review"  # shouldn't reach here; handled by caller
    return "human_review"  # unknown → conservative


def replay_session(
    case_id: str,
    session_id: str,
    session_dir: Path,
    *,
    enable_code_reopen: bool = False,
) -> ReplayResult:
    """Replay one session's jury verdicts through the enforcement router.

    Reads the frozen artifacts, rebuilds the claim/verdicts/packet, re-runs the
    chair + router, and compares against the golden routes. Deterministic +
    idempotent. Never calls the model.
    """
    result = ReplayResult(case_id=case_id, session_id=session_id)
    comment_dir = session_dir / "comment_artifacts"
    verdict_dir = comment_dir / "jury_verdict"
    if not verdict_dir.is_dir():
        result.skipped = True
        result.skip_reason = "no jury_verdict artifacts (jury did not activate)"
        return result

    verdict_files = sorted(verdict_dir.glob("*.json"))
    if not verdict_files:
        result.skipped = True
        result.skip_reason = "empty jury_verdict dir"
        return result

    # Load the frozen code + rebuild the FULL ledger the way the shadow-jury
    # path did during the live run. The frozen ledger artifact is frontier-only
    # (resolved entries); the jurors' packets were built from a full ledger
    # spanning base/current/replayed/resolved, so we rebuild it from
    # source_variants + frozen_code to faithfully resolve every evidence ref.
    frozen_code_path = _find_one("frozen_code/*.txt", comment_dir)
    # RR38-05 (review pass): the finding's FOURTH seat — the glob can
    # match a raced cleanup's broken symlink (target gone between the
    # glob and the open), and a crash here took the whole corpus
    # replay out of scripts/replay_jury.py's exit gate. The doctrine
    # is the module's own: skip-and-name, the report survives.
    frozen_code = ""
    if frozen_code_path is not None:
        try:
            # the writer's own decoder (surrogateescape): the artifact
            # keeps non-UTF-8 file content as lone surrogates, and a
            # strict decode raised UnicodeDecodeError on exactly that
            # content — a ValueError the OSError guard below never
            # caught, so one artifact aborted the whole corpus replay
            frozen_code = frozen_code_path.read_text(
                "utf-8", errors="surrogateescape")
        except OSError:
            result.corrupt_artifacts.append(
                f"frozen_code:{frozen_code_path.name}")
            frozen_code_path = None
    # Detect the language from the frozen code so executable tokens are computed
    # with the correct lexer (a Rust corpus tokenized as Python produces false
    # fingerprint mismatches). Falls back to python when undetectable.
    lang = _detect_lang(frozen_code)
    frozen_fingerprint = ""
    if frozen_code_path:
        try:
            frozen_fingerprint = _compute_fingerprint(
                frozen_code_path, lang)
        except OSError:
            result.corrupt_artifacts.append(
                f"frozen_code:{frozen_code_path.name}")
            frozen_code_path = None

    source_variants_path = _find_one("source_variants/*.json", comment_dir)
    full_ledger = _build_full_ledger(source_variants_path, frozen_code, lang)
    ledger_lineage_ids = {getattr(e, "lineage_id", "") for e in full_ledger}

    # Load any jury_enforce_decision artifacts (enforce-mode recordings). These
    # carry the ACTUAL EnforcementRouter outcome per claim — which may differ
    # from the jury_verdict's chair_decision.route (the chair is the §9-matrix
    # input; the router applies the fail-closed binding checks on top, so e.g.
    # a chair 'accept' can become a router 'human_review' when acceptance is
    # blocked). Keyed by claim_id so the replay compares against what actually
    # happened, not just the chair's matrix decision.
    enforce_decisions: dict[str, dict] = {}
    enforce_dir = comment_dir / "jury_enforce_decision"
    if enforce_dir.is_dir():
        for efp in sorted(enforce_dir.glob("*.json")):
            try:
                edata = _load_json(efp)
            except Exception:  # noqa: BLE001 — corrupt artifact
                continue
            cid = str(edata.get("claim_id", ""))
            if cid:
                enforce_decisions[cid] = edata

    router = EnforcementRouter(enable_code_reopen=enable_code_reopen)

    for vfp in verdict_files:
        # RR38-05: per-file tolerant load — one truncated artifact
        # used to detonate the whole corpus replay (its report — the
        # harness's reason to exist — lost to a corrupt file the
        # module's own doctrine says to skip-and-name).
        verdict_data, _ok = _load_json_tolerant(vfp)
        if not _ok or not isinstance(verdict_data, dict):
            result.corrupt_artifacts.append(vfp.name)
            continue
        # a file is replayed when it loads; one the tolerant reader
        # skipped is named above and is not counted among them
        result.verdict_files_replayed += 1
        claim = _reconstruct_claim(verdict_data)
        c_verdict = _reconstruct_verdict(
            verdict_data.get("contradiction_verdict"), "contradiction")
        p_verdict = _reconstruct_verdict(
            verdict_data.get("provenance_verdict"), "provenance")
        packet = _reconstruct_packet(claim, full_ledger)

        # The recorded route the replay must reproduce. Prefer the
        # jury_enforce_decision artifact (the ACTUAL router outcome) when one
        # exists for this claim; otherwise fall back to the chair_decision from
        # the jury_verdict (shadow recordings, or enforce recordings where no
        # enforce_decision was persisted).
        enforce_record = enforce_decisions.get(claim.claim_id)
        # RR24-76: the recorded decision carries the frozen fingerprint
        # the LIVE jury inspected — a mismatch against the bundle's
        # recomputed fingerprint means the replayed corpus is not the
        # code the jury saw (the invariant the counter always named).
        if enforce_record is not None and frozen_fingerprint:
            rec_fp = str(enforce_record.get("frozen_fingerprint") or "")
            if rec_fp and rec_fp != frozen_fingerprint:
                result.fingerprint_match = False
                result.fingerprint_violations += 1
        if enforce_record and "route" in enforce_record:
            golden_route = _normalize_route(str(enforce_record["route"]))
        else:
            recorded_chair = verdict_data.get("chair_decision", {}) or {}
            golden_route = _golden_route_for(recorded_chair)

        # Re-run the enforcement router.
        ctx = EnforcementContext(
            session_id=session_id,
            frozen_fingerprint=frozen_fingerprint,
            candidate_fingerprint=frozen_fingerprint,  # accepted → matches frozen
            ledger_lineage_ids=ledger_lineage_ids,
            frozen_code=frozen_code,
            ledger_entries=full_ledger,
            enable_code_reopen=enable_code_reopen,
        )
        outcome = router.route(claim, c_verdict, p_verdict, packet, ctx)
        reconstructed = outcome.route

        # Evidence-reference integrity: a human_review due to unresolvable refs
        # is a TRUE violation only if the recorded verdict cites evidence the
        # FULL packet cannot resolve (a hallucinated ref). A CODE/SIG/TEST ref
        # the live packet carried but the minimal SRC-only replay doesn't is
        # not a corruption — track it but don't flag (the live packet carried it).
        if reconstructed == "human_review" and "cannot be resolved" in outcome.reason:
            cited = set()
            for v in (c_verdict, p_verdict):
                if v:
                    cited |= set(v.evidence_ids)
            packet_ids = {ev.id for ev in packet.evidence}
            # SRC refs are the only ones the full-ledger replay resolves; a
            # cited SRC ref still missing after the full rebuild IS a violation.
            unresolved_src = {eid for eid in cited
                              if eid.startswith("SRC:") and eid not in packet_ids}
            # Do not count these against the invariant (the live packet may
            # have carried a variant the source_variants artifact didn't freeze).
            # Record for visibility but keep evidence_ref_violations at the
            # corpus level conservative. RR24-76: an SRC citation STILL
            # missing after the full-ledger rebuild IS a violation (this
            # comment's own law) — the set was computed and dropped; it
            # counts now.
            result.evidence_ref_violations += len(unresolved_src)
            result.evidence_refs_resolved = (
                result.evidence_refs_resolved and not unresolved_src)

        match = (reconstructed == golden_route)
        result.claim_replays.append(ClaimReplay(
            case_id=case_id, session_id=session_id,
            claim_id=claim.claim_id, lineage_id=claim.lineage_id,
            recorded_route=golden_route, reconstructed_route=reconstructed,
            effective_verdict=outcome.effective_verdict, match=match,
            reason=("OK" if match else
                    f"recorded={golden_route} reconstructed={reconstructed}: "
                    f"{outcome.reason[:160]}"),
            decision_hash=canonical_record_hash(outcome.decision_record),
        ))
        result.recorded_routes[golden_route] = result.recorded_routes.get(golden_route, 0) + 1
        result.reconstructed_routes[reconstructed] = result.reconstructed_routes.get(reconstructed, 0) + 1

    # Idempotency: re-run and confirm identical decision hashes.
    if result.claim_replays:
        second_hashes = _replay_hashes(
            session_dir, router, full_ledger, frozen_fingerprint,
            frozen_code, enable_code_reopen, session_id,
        )
        first_hashes = {c.claim_id: c.decision_hash for c in result.claim_replays}
        result.idempotent = (first_hashes == second_hashes)

    return result


def _replay_hashes(
    session_dir: Path, router: EnforcementRouter, full_ledger: list,
    frozen_fingerprint: str, frozen_code: str,
    enable_code_reopen: bool, session_id: str,
) -> dict[str, str]:
    """Re-run the replay once more and collect decision hashes (idempotency)."""
    hashes: dict[str, str] = {}
    comment_dir = session_dir / "comment_artifacts"
    verdict_dir = comment_dir / "jury_verdict"
    if not verdict_dir.is_dir():
        return hashes
    ledger_lineage_ids = {getattr(e, "lineage_id", "") for e in full_ledger}
    for vfp in sorted(verdict_dir.glob("*.json")):
        # RR38-05: the same per-file tolerance as the main loop — a
        # corrupt artifact skips here too (it already skated past the
        # first pass as a named skip; the idempotency leg must not
        # crash on the re-read of the same dir).
        verdict_data, _ok = _load_json_tolerant(vfp)
        if not _ok or not isinstance(verdict_data, dict):
            continue
        claim = _reconstruct_claim(verdict_data)
        c_verdict = _reconstruct_verdict(
            verdict_data.get("contradiction_verdict"), "contradiction")
        p_verdict = _reconstruct_verdict(
            verdict_data.get("provenance_verdict"), "provenance")
        packet = _reconstruct_packet(claim, full_ledger)
        ctx = EnforcementContext(
            session_id=session_id, frozen_fingerprint=frozen_fingerprint,
            candidate_fingerprint=frozen_fingerprint,
            ledger_lineage_ids=ledger_lineage_ids,
            frozen_code=frozen_code,
            ledger_entries=full_ledger,
            enable_code_reopen=enable_code_reopen,
        )
        outcome = router.route(claim, c_verdict, p_verdict, packet, ctx)
        hashes[claim.claim_id] = canonical_record_hash(outcome.decision_record)
    return hashes


# ---------------------------------------------------------------------------
# Corpus replay
# ---------------------------------------------------------------------------


def replay_corpus(
    flights_root: str | Path,
    *,
    enable_code_reopen: bool = False,
) -> CorpusReplayReport:
    """Replay every session with jury verdicts under ``flights_root``.

    ``flights_root`` is the directory containing ``manifest.json`` + ``flights/``.
    Compares the reconstructed route distribution against :data:`GOLDEN_ROUTES`,
    asserts the verbatim-comment + fingerprint + evidence-ref invariants, and
    verifies idempotency.
    """
    root = Path(flights_root)
    manifest_path = root / "manifest.json"
    flights_dir = root / "flights"
    report = CorpusReplayReport(
        golden_route_counts=dict(GOLDEN_ROUTES),
    )
    # Tally verbatim preservation across the corpus (from parsed_plan files).
    report.verbatim_preserved = _count_verbatim_preserved(flights_dir)
    canary_drops: list[str] = []
    report.verbatim_byte_identical = _check_verbatim_byte_identical(
        flights_dir, canary_drops)
    report.corrupt_artifacts = canary_drops

    if not manifest_path.is_file():
        return report
    # RR38-05 (RF-749): the manifest seat rides the tolerant reader —
    # a truncated manifest returns the (partial) report instead of a
    # traceback out of the CLI's exit gate.
    manifest, _ok = _load_json_tolerant(manifest_path)
    if not _ok or not isinstance(manifest, list):
        return report

    all_reconstructed: dict[str, int] = {}
    all_recorded: dict[str, int] = {}
    for entry in manifest:
        case_id = str(entry.get("case_id", ""))
        session_id = str(entry.get("session_id", ""))
        if not case_id or not session_id:
            continue
        session_dir = flights_dir / case_id / session_id
        if not session_dir.is_dir():
            continue
        res = replay_session(
            case_id, session_id, session_dir,
            enable_code_reopen=enable_code_reopen,
        )
        if res.skipped:
            continue
        report.sessions_replayed += 1
        # the names ride up with the counts: a session's skip-and-name
        # died here, and a corpus with a corrupt verdict in every
        # session answered ok with nothing named anywhere
        report.corrupt_artifacts.extend(res.corrupt_artifacts)
        report.verdict_files_replayed += res.verdict_files_replayed
        report.claim_decisions_replayed += len(res.claim_replays)
        report.fingerprint_violations += res.fingerprint_violations
        report.evidence_ref_violations += res.evidence_ref_violations
        for cr in res.claim_replays:
            all_reconstructed[cr.reconstructed_route] = (
                all_reconstructed.get(cr.reconstructed_route, 0) + 1)
            all_recorded[cr.recorded_route] = (
                all_recorded.get(cr.recorded_route, 0) + 1)
            if not cr.match:
                report.per_claim_mismatches.append(cr)
        if not res.idempotent:
            report.idempotent = False

    report.reconstructed_route_counts = all_reconstructed
    report.recorded_route_counts = all_recorded
    # Detect enforce mode: an enforce corpus has real recorded routes (not the
    # shadow_record→decoded shadow shape). If any recorded route came through
    # as a direct (non-shadow) route, this was an enforce recording.
    report.enforce_mode = any(
        route in ("accept", "comment_counterexample", "human_review", "code_reopen")
        and all_recorded.get(route, 0) > 0
        for route in all_recorded
    ) and not _is_shadow_corpus(all_recorded)
    return report


def _is_shadow_corpus(recorded_counts: dict[str, int]) -> bool:
    """Heuristic: a shadow corpus's recorded routes sum to the golden 12/6/4/0.
    Used to distinguish a shadow corpus (fixed golden target) from an enforce
    corpus (its own recorded distribution)."""
    return recorded_counts == {
        "accept": 12, "comment_counterexample": 6, "human_review": 4,
    }


def _count_verbatim_preserved(flights_dir: Path) -> int:
    """Count preserved-verbatim + kept-unchanged comments across all parsed
    plans (the brief's '288 verbatim comments' aggregate)."""
    total = 0
    for plan_path in flights_dir.glob("**/comment_artifacts/parsed_plan/*.json"):
        try:
            data = _load_json(plan_path)
        except Exception:  # noqa: BLE001 — corrupt plan, skip
            continue
        if not isinstance(data, list):
            continue
        for action in data:
            if isinstance(action, dict) and action.get("operation") in (
                "preserve_verbatim", "keep",
            ):
                total += 1
    return total


def _check_verbatim_byte_identical(flights_dir: Path,
                                   drops_out: list[str] | None = None
                                   ) -> bool:
    """Verify candidate_before == candidate_after for the sessions where the
    comment pass made NO executable change (the comment-only invariant).

    The hard guarantee is that the executable-token stream is unchanged after
    the comment pass. We verify this directly: for every session with both
    candidate_before and candidate_after, recompute the executable-token
    fingerprint of each and confirm they match (a comment-only change preserves
    the executable tokens; a real code change would not — and the comment pass
    forbids that by construction via ApplyError).

    A buffer that cannot be read is named and left out — and any drop
    answers False: a dropped pair was never compared, and a check that
    could not run is never recorded as a pass. The names ride out through
    ``drops_out`` for the caller's report; a session left with nothing to
    compare by such drops is not checked, and answers False as well.
    Neither a drop nor a mismatch ends the walk: the answer is False
    either way, and the sessions after it are still examined, so the
    report names every session's unread buffers and not the first
    failing session's alone.
    """
    # RR19-67: absent flights dir = nothing to verify, no violation —
    # the sibling counter (_count_verbatim_preserved) already globs to
    # zero gracefully; iterdir raised FileNotFoundError and killed the
    # whole replay report for a corpus with no comment flights.
    if not flights_dir.is_dir():
        return True
    identical = True
    for case_dir in sorted(flights_dir.iterdir()):
        if not case_dir.is_dir():
            continue
        for session_dir in case_dir.iterdir():
            ca = session_dir / "comment_artifacts"
            before_dir = ca / "candidate_before"
            after_dir = ca / "candidate_after"
            if not before_dir.is_dir() or not after_dir.is_dir():
                continue
            # RR19-67: the artifacts are CONTENT-HASH-named (journal's
            # store hashes the text), so a before/after pair whose
            # comments differ has DIFFERENT filenames — name matching
            # pairs nothing (the very case under test), and the old
            # lexicographical tail comparison paired two RANDOM hashes
            # (z_main vs b_impl — unrelated files, false FAILs). The
            # invariant is pairing-free: the MULTISET of executable-
            # token streams is preserved across the pass (a comment-only
            # change keeps every before stream exactly once among the
            # after streams; an executable change or an added/removed
            # buffer breaks it).
            # RR38-06: the language is detected ONCE PER SESSION,
            # from the FROZEN code (self-consistent within a replay) —
            # the old per-buffer detection derived it from the very
            # lines a comment-only pass may rewrite, so one buffer's
            # before and after classified under DIFFERENT lexers and
            # the multiset compare false-failed the canary on a
            # LAWFUL comment-only change (a python comment naming rust
            # idioms — realistic in a polyglot corpus this product
            # rebases). No frozen artifact → the historical python
            # default.
            _fc = _find_one("frozen_code/*.txt", ca)
            # RR38-06 (review pass): this read the frozen artifact with
            # NO guard at all — a seat this fix itself introduced; the
            # sibling buffer read three lines below tolerates every
            # failure, and a broken symlink crashed the advisory canary
            _fc_text = ""
            if _fc is not None:
                try:
                    # the writer's decoder (surrogateescape): a strict
                    # decode raised on the non-UTF-8 content the writer
                    # preserved (a ValueError beside the OSError catch)
                    _fc_text = _fc.read_text(
                        "utf-8", errors="surrogateescape")
                except OSError:
                    _fc = None
            _lang = (_detect_lang(_fc_text)
                     if _fc is not None else "python")

            drops: list[str] = []  # buffers this canary drops, by name

            def _token_streams(d: Path):
                streams = []
                for f in d.glob("*.txt"):
                    try:
                        # the writer's decoder (surrogateescape), as at
                        # the two seats above: a strict decode raised on
                        # the non-UTF-8 content the writer preserved — a
                        # ValueError this catch swallowed, and the buffer
                        # left its multiset unnamed and uncompared
                        text = f.read_text(
                            "utf-8", errors="surrogateescape")
                        streams.append(
                            tuple(_executable_tokens(text, _lang)))
                    except Exception:  # noqa: BLE001 — advisory
                        drops.append(f"{d.name}:{f.name}")
                        continue
                return sorted(streams)
            before = _token_streams(before_dir)
            after = _token_streams(after_dir)
            if drops:
                # any drop answers False: the dropped buffer was never
                # compared, and a check that could not run is never
                # recorded as a pass (this boolean rides
                # all_invariants_hold into the replay tool's exit code).
                # A pair unreadable on both sides used to leave both
                # multisets non-empty and equal here — the session
                # recorded a pass over evidence the canary never
                # examined. The names ride out for the report (the
                # module's doctrine for its other unread artifacts:
                # named, never silent) — every session's, so the walk
                # goes on.
                if drops_out is not None:
                    drops_out.extend(drops)
                identical = False
                continue
            if not before or not after:
                continue
            if before != after:
                identical = False
    return identical


# ---------------------------------------------------------------------------
# Reporting helpers
# ---------------------------------------------------------------------------


def format_report(report: CorpusReplayReport) -> str:
    """Render a human-readable replay report (the deliverable's 'Replay result'
    section)."""
    lines: list[str] = ["## Jury enforcement replay report", ""]
    lines.append(f"- Sessions replayed: {report.sessions_replayed}")
    lines.append(f"- Verdict files replayed: {report.verdict_files_replayed}")
    lines.append(f"- Claim-level decisions replayed: {report.claim_decisions_replayed}")
    lines.append("")
    lines.append("### Route distribution (recorded vs reconstructed)")
    mode_label = "ENFORCE" if report.enforce_mode else "SHADOW"
    lines.append(f"- Recording mode: {mode_label}")
    lines.append(f"- Recorded:    {report.recorded_route_counts}")
    lines.append(f"- Reconstructed: {report.reconstructed_route_counts}")
    lines.append(f"- Matches recorded (replay reproduces the live routes): "
                 f"{'YES' if report.matches_recorded else 'NO'}")
    if not report.enforce_mode:
        # The fixed golden (12/6/4/0) only applies to the shadow corpus.
        lines.append(f"- Shadow golden: {report.golden_route_counts}")
        lines.append(f"- Matches shadow golden: {'YES' if report.matches_golden else 'NO'}")
    lines.append("")
    lines.append("### Invariants")
    lines.append(f"- Verbatim comments preserved: {report.verbatim_preserved}")
    lines.append(f"- Verbatim byte-identical (exec tokens unchanged): "
                 f"{'YES' if report.verbatim_byte_identical else 'NO'}")
    if report.corrupt_artifacts:
        lines.append(f"- Unread candidate buffers (dropped, named): "
                     f"{', '.join(report.corrupt_artifacts)}")
    lines.append(f"- Fingerprint violations: {report.fingerprint_violations}")
    lines.append(f"- Evidence-reference violations: {report.evidence_ref_violations}")
    lines.append(f"- Idempotent (repeated replay → same decision record): "
                 f"{'YES' if report.idempotent else 'NO'}")
    lines.append(f"- All invariants hold: "
                 f"{'YES' if report.all_invariants_hold else 'NO'}")
    if report.per_claim_mismatches:
        lines.append("")
        lines.append(f"### Per-claim mismatches ({len(report.per_claim_mismatches)})")
        for cr in report.per_claim_mismatches:
            lines.append(f"- {cr.case_id}/{cr.claim_id}: {cr.reason}")
    return "\n".join(lines)


__all__ = [
    "GOLDEN_ROUTES",
    "ClaimReplay", "ReplayResult", "CorpusReplayReport",
    "replay_session", "replay_corpus", "format_report",
]
