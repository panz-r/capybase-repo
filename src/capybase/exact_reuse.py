"""Exact history reuse — replay a prior accepted resolution verbatim (#9 step 4).

When capybase has resolved an *identical* conflict before (same normalized
base/current/replayed shape and preimage, same language, same region kind, same
file path, with a prior accepted outcome and validation evidence), there's no
reason to spend an LLM call or re-run the structural resolver: replay the prior
resolution verbatim.

This is the conservative ``rerere++ exact`` mechanism — deliberately NOT fuzzy
patch reuse. The trust conditions are strict (all required), so the matching
surface is small and safe:

  1. same normalized base/current/replayed conflict shape (exact, via
     :func:`capybase.memory.shape.conflict_shape_hash`),
  1b. same conflict preimage — all three sides normalized-equal (rerere
     semantics: the SAME conflict seen again, never a same-shaped stranger),
  2. same language (strict: present on both sides, exact match),
  3. same region kind (strict: present on both sides, exact match),
  4. same file path (strict: present on both sides, exact repo-relative match
     — the shape hash is content-independent, so this condition is
     load-bearing),
  5. prior outcome ``accepted`` (escalated outcomes are never reused — this is
     the "no human-correction recorded" gate in v1; a correction store would
     tighten it further),
  6. the prior carries evidence of validation: tests passed OR future probe
     passed OR no recorded diagnostics (stored on the experience's features),
  7. (hook) not a recorded human-correction/revert — vacuously true today.

**Always on, no flag** (per design): the reused candidate is built and returned,
but the orchestrator runs it through the IDENTICAL validation gauntlet
(obligations, diagnostics, future obligations, strictness). A stale or wrong
reuse fails validation and falls through to structural/LLM exactly as if the
reuse never matched — so bugs surface immediately without a flag. The reuse is a
speed/quality optimization, never a correctness bypass.

Pure: :func:`find_exact_reuse` reads the store + the new conflict and returns a
:class:`ReuseCandidate` (the resolved text + the matched experience's provenance)
or None. The orchestrator owns validation + the dispatch (it's the sole mutator).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from capybase.memory.shape import conflict_shape_hash


_LEAD_WS_RE = re.compile(r"^(\s*)(.*)$")
_WS_RUN_RE = re.compile(r"\s+")


def _normalize_preimage(text: str) -> str:
    """Preimage equality WITH indentation preserved.

    RR18-43: the shape module's ``_normalize`` strips leading
    whitespace — right for content-free edit SHAPES, catastrophic
    for PREIMAGE equality: a conflict at indent 4 and the same
    text at indent 8 normalized identically, and the stored
    resolution (4 spaces) replayed verbatim into the 8-space site
    — IndentationError in python, silent re-scoping elsewhere.
    Here the LEADING whitespace is semantic and preserved
    verbatim; internal whitespace runs stay cosmetic (collapsed,
    as before) and trailing whitespace drops.
    """
    # RR39-76: strip the CR before the lead match — \s in the lead
    # group matched the CR of a CRLF terminator, so an indented blank
    # line ("    \r") normalized with its \r attached and preimage
    # equality failed strictly on the terminator convention (rerere
    # false-negative near-misses on mixed-ending repos).
    lines = ([ln.rstrip("\r") for ln in text.split("\n")]
             if text else [""])
    out = []
    for ln in lines:
        # RR40-20: a whitespace-only line has no content to indent —
        # the greedy lead kept "    " while a bare blank kept "", and
        # the two preimages hashed apart (an exact-reuse miss on
        # blank-line indentation alone)
        if not ln.strip():
            out.append("")
            continue
        m = _LEAD_WS_RE.match(ln)
        lead, rest = m.group(1), m.group(2)
        out.append(lead + _WS_RUN_RE.sub(" ", rest.rstrip()))
    return "\n".join(out)

if TYPE_CHECKING:
    from capybase.memory.store import Experience, ExperienceStore


@dataclass(frozen=True)
class ReuseCandidate:
    """A verbatim reuse of a prior accepted resolution.

    ``resolved_text`` is the prior resolution to replay. ``source_summary`` is
    the matched experience's example summary (for journaling/reporting). The
    orchestrator wraps this in a CandidateResolution with
    ``provenance="exact_history_reuse"`` and validates it like any candidate.

    ``matched_conditions`` records WHICH trust conditions the match satisfied
    (#idea 8 auditability) — e.g. ["shape=abc123", "language=python",
    "region_kind=function", "outcome=accepted", "evidence=clean"]. ``near_misses``
    records the same-shape priors that were REJECTED and why — so a skip isn't
    indistinguishable from an empty store.
    """

    resolved_text: str
    source_summary: str
    source_session: str
    matched_conditions: tuple[str, ...] = ()
    near_misses: tuple[str, ...] = ()
    skip_reason: str = ""  # set when constructed as a "skipped" sentinel


def _validation_evidence(exp: "Experience") -> bool:
    """Condition 6: the prior accepted carries validation evidence.

    An accepted experience with recorded test/probe success (or no recorded
    diagnostics) is trustworthy to reuse. We check the merged features for:
    - tests_passed == True, OR
    - future_apply_probe applies == True, OR
    - no introduced_diagnostics (a clean prior validation).

    Absent features (old records) are treated as evidence-positive: an accepted
    resolution that passed the gauntlet once is reusable; the re-validation is
    the backstop.
    """
    feats = exp.validator_features or {}
    if feats.get("tests_passed") is True:
        return True
    if feats.get("future_apply_probe_applies") is True:
        return True
    # No introduced diagnostics = a clean prior validation.
    diag = feats.get("introduced_diagnostics")
    if diag is None or diag == 0:
        return True
    return False


def find_exact_reuse(
    *,
    unit: Any,
    store: "ExperienceStore | None",
    language: str | None,
    region_kind: str,
    path: str | None = None,
) -> ReuseCandidate | None:
    """Find a prior accepted resolution to replay verbatim (#9 step 4 / #idea 8).

    Scans the store's accepted experiences for one matching ALL trust conditions
    (same conflict shape, same language, same region kind, same path, accepted
    outcome, validation evidence). Returns the FIRST match (oldest-first store
    order) as a :class:`ReuseCandidate` carrying ``matched_conditions`` (which
    conditions satisfied) + ``near_misses`` (same-shape priors that were rejected
    + why).

    The **path** condition is load-bearing: the conflict-shape hash is
    intentionally content-independent (it captures the per-side edit structure —
    added/removed/changed line counts), so two conflicts in *different files*
    with the same edit structure hash equal. Without the path check, a resolution
    from one file can be verbatim-replayed into a structurally-unrelated file —
    the live eval showed ``rust_port_test``'s ``port: 9090`` resolution replayed
    into ``rust_impl``'s ``src/config.rs`` hunk because both had the same shape.
    Path is matched on the repo-relative path both sides record (exact string
    match, forward-slash normalized); a path unknown on either side is a
    near-miss (the strict gate), never a skip — a query with no path matches
    nothing.

    Returns None when no store, or when there's nothing to reuse from. When the
    store has same-shape priors but none passed all conditions, returns a
    ``ReuseCandidate`` with ``skip_reason="no full match"`` + the near-misses — so
    the caller can journal WHY reuse didn't apply (not just "no match", which is
    indistinguishable from an empty store). Never raises on a no-match; an internal
    exception propagates (the orchestrator emits an advisory, #idea 4).

    ``unit`` is the new ConflictUnit; ``region_kind`` is its coarse kind.
    """
    if store is None:
        return None
    # NOTE: we deliberately do NOT wrap this in try/except. A genuine "no match"
    # returns a skip sentinel below; an exception (corrupt store, bug) propagates
    # to the orchestrator, which catches it and emits an exact_reuse_failed
    # advisory (#idea 4) — so a failure is visible rather than mislabeled.
    base = getattr(getattr(unit, "base", None), "text", "") or ""
    current = getattr(getattr(unit, "current", None), "text", "") or ""
    replayed = getattr(getattr(unit, "replayed", None), "text", "") or ""
    if not current and not replayed:
        return None  # nothing to reuse from
    target_shape = conflict_shape_hash(
        base=base, current=current, replayed=replayed
    )
    # Normalize the query path once (repo-relative, forward-slashes).
    target_path = (path or getattr(unit, "path", "") or "").replace("\\", "/").strip()
    near_misses: list[str] = []
    for exp in store.accepted():
        # Condition 1: same conflict shape.
        if not exp.conflict_shape or exp.conflict_shape != target_shape:
            continue
        # Condition 1b (RR-F-35): same conflict PREIMAGE. The shape hash
        # is content-free (per-side line counts only), so two UNRELATED
        # conflicts in the same file with the same edit structure collide
        # on every other condition — and the stored resolution for one
        # spliced into the other's region obliterates it (def add's
        # accepted resolution replayed into def multiply's span: same
        # path, same region kind, both sides +1 line; the downstream
        # validators pass — the wrong content is syntactically valid and
        # in-span, the token-set drop is only a soft warning). The stored
        # example carries the verbatim preimage; require normalized
        # equality of all three sides (rerere semantics: EXACT reuse is
        # for the SAME conflict seen again — a retried/replayed rebase —
        # not for same-shaped strangers; those fall through to the
        # structural/LLM resolvers like any novel conflict).
        if (
            _normalize_preimage(getattr(exp.example, "base", "") or "")
            != _normalize_preimage(base)
            or _normalize_preimage(
                getattr(exp.example, "current", "") or "")
            != _normalize_preimage(current)
            or _normalize_preimage(
                getattr(exp.example, "replayed", "") or "")
            != _normalize_preimage(replayed)
        ):
            near_misses.append(
                f"{exp.example.summary}: different conflict content "
                f"(same shape)")
            continue
        # This prior matches the SHAPE — a candidate for near-miss recording.
        # Conditions 2-7 narrow it; each failure is a near-miss with a reason.
        # Condition 2: same language — STRICT means BOTH sides
        # present (RR35-28): the old truthy-skip let a record with an
        # empty language (pre-stamping) or a query with None (the
        # live caller passes undetected languages as None) bypass the
        # gate entirely — a python resolution matching a rust unit on
        # the same conflict text. Absence on EITHER side is a
        # near-miss with its own reason, never a match.
        if language is None or not exp.language:
            near_misses.append(f"{exp.example.summary}: language "
                               f"unknown on a side (query "
                               f"{language!r}, record "
                               f"{exp.language!r}) — strict gate")
            continue
        if exp.language != language:
            near_misses.append(f"{exp.example.summary}: wrong language ({exp.language})")
            continue
        # Condition 3: same region kind — the structural coordinate.
        # RR35-28 (the review pass's completion): this gate and the
        # path gate below kept the truthy-skip shape the language
        # gate shed — a record with an empty region_kind (or a query
        # without one) bypassed the gate entirely. The docstring's
        # contract is strict: ALL conditions required, both sides
        # present; absence is a near-miss with its own reason.
        if region_kind is None or not exp.region_kind:
            near_misses.append(f"{exp.example.summary}: region kind "
                               f"unknown on a side (query "
                               f"{region_kind!r}, record "
                               f"{exp.region_kind!r}) — strict gate")
            continue
        if exp.region_kind != region_kind:
            near_misses.append(f"{exp.example.summary}: wrong region kind ({exp.region_kind})")
            continue
        # Condition 4: same file path. The shape hash is content-independent, so
        # two different files with the same edit structure collide here — the path
        # check prevents a resolution from one file leaking into another.
        exp_path = (exp.path or "").replace("\\", "/").strip()
        if not target_path or not exp_path:
            near_misses.append(f"{exp.example.summary}: path unknown "
                               f"on a side (query {target_path!r}, "
                               f"record {exp_path!r}) — strict gate")
            continue
        if exp_path != target_path:
            near_misses.append(f"{exp.example.summary}: wrong path ({exp.path})")
            continue
        # Condition 5: prior outcome accepted (store.accepted() already
        # filters to outcome == "accepted", so this is guaranteed; the check
        # is documented here for the contract).
        if exp.outcome != "accepted":
            near_misses.append(f"{exp.example.summary}: non-accepted outcome ({exp.outcome})")
            continue
        # Condition 6: validation evidence.
        if not _validation_evidence(exp):
            near_misses.append(f"{exp.example.summary}: no validation evidence")
            continue
        # Condition 7 (hook): no recorded human-correction/revert. None are
        # recorded today → vacuously true. A future correction store would
        # check it here.
        # RR24-65: an EMPTY resolved text is a legitimate
        # DELETION resolution — the or-"" + falsy check conflated
        # it with a MISSING one and near-missed every intentional
        # deletion as 'empty resolved text', forcing the LLM
        # ladder (which may resurrect the deleted block) for
        # conflicts the corpus had already settled. Only a MISSING
        # (None) resolution is defective.
        if exp.example.resolved is None:
            near_misses.append(f"{exp.example.summary}: missing resolved text")
            continue
        resolved = exp.example.resolved
        # s27-72 (sixth pass): span-size sanity — the stored resolution must
        # be REGION-scaled relative to the sides it claims to resolve. A
        # whole-file text recorded on a marker-region experience (the
        # convergence-seed inversion, or any whole-file-on-region shape in
        # pre-fix stores) would splice an entire stale file into the region.
        # Generous bound: 3x the larger side + 10 lines of legitimate
        # expansion (the sibling guard pattern from _try_step_pattern_reuse).
        # RR20-26: BASE rides the bound too — a contraction conflict
        # (both sides shrank a large base block; the accepted
        # resolution legitimately spans base scale) read
        # side_max = max(3, 4, 1) = 4 and a 25-line resolution was
        # falsely filed as whole-file-on-region, dropping the exact
        # history reuse to an LLM re-synthesis. The guard's purpose —
        # refusing a record FAR beyond the region — is untouched: a
        # whole-file record still exceeds 3x base + 10.
        # RR37-23: the PHYSICAL axis at all four counts — splitlines()
        # also breaks at \x0b \x0c \x1c-\x1e \x85 \u2028 \u2029, so a
        # resolution carrying one over-counted into a false near-miss
        # and dropped exact reuse to a re-synthesis (the in-file twin
        # _normalize_preimage's splitter; the trailing element the
        # split exposes is irrelevant under a max(..., 1) + ratio guard)
        _side_max = max(
            len(base.split("\n")),
            len(current.split("\n")), len(replayed.split("\n")), 1)
        if len(resolved.split("\n")) > 3 * _side_max + 10:
            near_misses.append(
                f"{exp.example.summary}: resolved {len(resolved.split(chr(10)))}L "
                f">> region (~{_side_max}L) — whole-file-on-region record")
            continue
        # Full match — record the conditions that matched (#idea 8 auditability).
        conditions = [
            f"shape={target_shape}",
            # No `or 'any'` fallbacks: the strict gates above continue on
            # any absent language/region kind/path, so all three are
            # present here and 'any' would spell a tolerance no gate
            # accepts. The evidence spells no fallback either: condition
            # 6 has already let only an experience with evidence here.
            f"language={exp.language}",
            f"region_kind={exp.region_kind}",
            f"path={exp.path}",
            "outcome=accepted",
            "evidence=" + (
                "tests_passed" if (exp.validator_features or {}).get("tests_passed") is True
                else "clean"
            ),
        ]
        return ReuseCandidate(
            resolved_text=resolved,
            source_summary=exp.example.summary,
            source_session=exp.session_id,
            matched_conditions=tuple(conditions),
            near_misses=tuple(near_misses),
        )
    # No full match. If there were near-misses (same-shape priors that failed a
    # later condition), return a skip sentinel carrying them — so the caller can
    # journal WHY (e.g. "1 wrong language, 1 no evidence") rather than the opaque
    # "no exact match". If there were no same-shape priors at all, return None
    # (genuine empty-match case).
    if near_misses:
        return ReuseCandidate(
            resolved_text="", source_summary="", source_session="",
            skip_reason="no full match", near_misses=tuple(near_misses),
        )
    return None
