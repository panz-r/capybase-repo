"""M15-4: hypothesis-DISCRIMINATING evidence acquisition.

The investigation state retains COMPETING hypotheses and their
UNRESOLVED DIFFERENCES (``HypothesisGraph.unresolved_differences``);
this module acquires the observation that could CHANGE THE REPAIR
STRATEGY — not merely "relevant" context.

A discriminating observation is DETERMINISTIC (a repo scan — never a
judgment), BOUNDED (a fixed vocabulary of four probes), and TARGETED
(it is only run when it bears on an unresolved difference). The
decision endpoint may CHOOSE which observation to acquire next; the
probe itself is Capybase code and repo-origin evidence.

THE ABSENCE LAW: an observation that finds nothing corroborates
NOTHING and refutes NOTHING — absence of examples is never proof of
falsity. Only POSITIVE evidence upgrades a claim
(INSUFFICIENT_EVIDENCE -> SUPPORTED, with the observation named as the
evidence source); nothing here ever downgrades or refutes on absence.
"""

from __future__ import annotations

import re

from dataclasses import dataclass, field

from capybase.hypothesis import (
    DETERMINISTIC,
    VERDICT_CONTRADICTED,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
    ClaimVerdict,
    EvolutionHypothesis,
    HypothesisGraph,
    claim_from_strings,
)
from capybase.search_expansion import SearchExpander

#: The bounded observation vocabulary. Each probe is a deterministic
#: repo scan whose outcome bears on a KNOWN hypothesis-pair difference:
OBS_FIND_MIGRATED_CALLERS = "find_migrated_callers"
#:   do call sites ALREADY use the evolved form? (direct migration is
#:   the repo's own pattern vs an adapter is needed — the strategy fork)
OBS_FIND_TARGET_ERA_DECLARATION = "find_target_era_declaration"
#:   does the evolved entity's declaration exist in a header? (MOVED_TO
#:   with a live declaration vs a rename-with-drift)
OBS_COUNT_OLD_SITES_REMAINING = "count_old_sites_remaining"
#:   how many old-form sites remain? (DELETED vs MOVED_TO)
OBS_CHECK_SIGNATURE_ARITY = "check_signature_arity"
#:   does the evolved definition's arity match the old call sites?
#:   (ADAPT_CALLSITE vs PROPAGATE_SIGNATURE)
OBSERVATIONS = (
    OBS_FIND_MIGRATED_CALLERS,
    OBS_FIND_TARGET_ERA_DECLARATION,
    OBS_COUNT_OLD_SITES_REMAINING,
    OBS_CHECK_SIGNATURE_ARITY,
)

#: Which difference kinds each observation bears on (the targeting
#: rule: an observation runs only when it can change a live difference).
BEARS_ON = {
    # RR24-77: positive migration evidence discriminates
    # deleted_vs_migrated too — routing that difference ONLY to the
    # count observation (which corroborate cannot act on) left the
    # pair permanently undiscriminable.
    OBS_FIND_MIGRATED_CALLERS: ("competing_objects",
                                "deleted_vs_migrated"),
    OBS_FIND_TARGET_ERA_DECLARATION: ("competing_objects",
                                      "deleted_vs_migrated"),
    OBS_COUNT_OLD_SITES_REMAINING: ("deleted_vs_migrated",),
    OBS_CHECK_SIGNATURE_ARITY: ("competing_objects",),
}


@dataclass
class ObservationOutcome:
    """What one deterministic probe found — evidence, never a verdict."""

    observation: str
    symbol: str
    found: list[dict] = field(default_factory=list)
    evidence: dict = field(default_factory=dict)

    @property
    def found_any(self) -> bool:
        return bool(self.found)


class Observer:
    """The deterministic probes (repo scans; SystemOne only ever CHOOSES
    among them — it never fabricates an observation)."""

    def __init__(self, expander: SearchExpander) -> None:
        self.expander = expander

    def observe(self, observation: str, *, symbol: str,
                evolved_symbol: str = "",
                evolved_path: str = "",
                evolved_line: "int | None" = None) -> ObservationOutcome:
        if observation not in OBSERVATIONS:
            raise ValueError(
                f"observation {observation!r} outside the bounded "
                f"vocabulary {OBSERVATIONS}")
        # RR53-12: evolved_line rides through to the probes that
        # exclude by SITE (the migrated-callers filter); the probes
        # that ignore it accept **kwargs-free signatures via the
        # default (the other _observe_* take no evolved_line param —
        # pass it only when the target accepts it). RR55-06: the
        # dispatch reads PARAMETERS ONLY (positional + keyword-only —
        # argcount alone misses the keyword-only probes and the def
        # site leaked through the no-line branch in the same breath);
        # co_varnames also carries locals, so a future probe with a
        # local named evolved_line would have matched and the call
        # then raised TypeError on the unexpected kwarg.
        target_probe = getattr(self, f"_observe_{observation}")
        _code = target_probe.__code__
        _nparams = _code.co_argcount + _code.co_kwonlyargcount
        if "evolved_line" in _code.co_varnames[:_nparams]:
            return target_probe(
                symbol=symbol, evolved_symbol=evolved_symbol,
                evolved_path=evolved_path, evolved_line=evolved_line)
        return target_probe(
            symbol=symbol, evolved_symbol=evolved_symbol,
            evolved_path=evolved_path)

    # probe: call sites of the EVOLVED form, excluding its definition —
    # positive evidence that the repo itself already migrated callers.
    def _observe_find_migrated_callers(
            self, *, symbol: str, evolved_symbol: str,
            evolved_path: str,
            evolved_line: "int | None" = None) -> ObservationOutcome:
        target = evolved_symbol or symbol
        res = self.expander.expand("original_callers", target)
        # RR53-12: SITE-level exclusion (the expander's own contract) —
        # the old file-level filter (repo_path != evolved_path) dropped
        # legitimate SAME-FILE callers of the evolved name; only the
        # definition site itself is the correspondence, not its file.
        found = [{"repo_path": h.anchor.repo_path, "line": h.anchor.line,
                  "line_text": h.line_text}
                 for h in res.hits
                 if (h.anchor.repo_path, h.anchor.line)
                 != (evolved_path, evolved_line)]
        return ObservationOutcome(
            observation=OBS_FIND_MIGRATED_CALLERS, symbol=target,
            found=found,
            evidence={"callers_of": target, "callers_found": len(found)})

    # probe: a DECLARATION of the evolved form in a header — positive
    # evidence the evolved entity is first-class (not a local drift).
    def _observe_find_target_era_declaration(
            self, *, symbol: str, evolved_symbol: str,
            evolved_path: str) -> ObservationOutcome:
        target = evolved_symbol or symbol
        res = self.expander.expand("moved_to_object", target)
        found = [{"repo_path": h.anchor.repo_path, "line": h.anchor.line,
                  "line_text": h.line_text}
                 for h in res.hits
                 if h.anchor.repo_path.endswith((".h", ".hpp", ".hh"))]
        return ObservationOutcome(
            observation=OBS_FIND_TARGET_ERA_DECLARATION, symbol=target,
            found=found,
            evidence={"declaration_of": target,
                      "headers_found": len(found)})

    # probe: how many OLD-form sites remain (a DELETED symbol leaves
    # zero; a MOVED symbol's old sites are the migration to-do list).
    def _observe_count_old_sites_remaining(
            self, *, symbol: str, evolved_symbol: str,
            evolved_path: str) -> ObservationOutcome:
        res = self.expander.expand("original_callers", symbol)
        found = [{"repo_path": h.anchor.repo_path, "line": h.anchor.line,
                  "line_text": h.line_text} for h in res.hits]
        return ObservationOutcome(
            observation=OBS_COUNT_OLD_SITES_REMAINING, symbol=symbol,
            found=found,
            evidence={"old_form_sites": len(found),
                      "note": ("zero remaining sites corroborates DELETED "
                               "only POSITIVELY paired with zero — absence "
                               "alone never proves deletion")})

    # probe: arity of the evolved definition vs the old call sites —
    # the ADAPT_CALLSITE vs PROPAGATE_SIGNATURE fork.
    def _observe_check_signature_arity(
            self, *, symbol: str, evolved_symbol: str,
            evolved_path: str) -> ObservationOutcome:
        target = evolved_symbol or symbol
        defs = self.expander.expand("moved_to_object", target)
        def_arity = None
        def_site = None
        for h in defs.hits:
            arity = _param_count(h.line_text)
            if arity is not None:
                def_arity, def_site = arity, (h.anchor.repo_path,
                                              h.anchor.line)
                break
        calls = self.expander.expand("original_callers", symbol)
        # RR53-09: the symbol's own group, not the enclosing head —
        # and (RR55-06, the unlanded provenance leg of the blueprint)
        # the COUNTED-GROUP PROVENANCE rides the evidence: which site,
        # at which group offset, produced each arity — a reader can
        # verify the anchored group was the symbol's own without
        # re-deriving the scan.
        call_arities: set = set()
        call_provenance: list[dict] = []
        for h in calls.hits:
            anchor = _symbol_group_anchor(h.line_text, symbol)
            arity = _param_count(h.line_text, anchor)
            if arity is not None:
                call_arities.add(arity)
                call_provenance.append({
                    "repo_path": h.anchor.repo_path,
                    "line": h.anchor.line,
                    "group_offset": anchor})
        return ObservationOutcome(
            observation=OBS_CHECK_SIGNATURE_ARITY, symbol=target,
            found=[{"repo_path": def_site[0], "line": def_site[1],
                    "line_text": f"def_arity={def_arity}"}]
            if def_site else [],
            evidence={"definition_arity": def_arity,
                      "old_call_arities": sorted(call_arities),
                      "counted_group_provenance": call_provenance,
                      "definition_site": def_site})


def _symbol_group_anchor(line: str, symbol: str) -> int:
    """RR53-09: the offset of the symbol's OWN argument group.

    The caller scans already matched ``\\b{symbol}\\s*(`` — carry that
    offset into the paren walk so CALL lines count the symbol's group,
    not the line's first (enclosing) one.
    """
    m = re.search(rf"\b{re.escape(symbol)}\s*\(", line)
    return m.start() if m else 0


def _param_count(text: str, anchor: int = 0) -> int | None:
    """Count top-level parameters in the symbol's OWN parenthesized
    group (balanced-paren, string-blind — a heuristic scan,
    evidence-grade not parser-grade). RR53-09: `anchor` pins the walk
    to the symbol's match offset — the FIRST group on the line is the
    ENCLOSING group for predicate-style call heads (`if (compute(x, y)
    > 0) {` counted 1 while the true arity is 2 — `_arity_claims` then
    minted false deterministic ARGUMENT_ADDED verdicts and masked real
    drift via max(old)). Definition lines pass no anchor (the guard
    already pins them to the symbol-at-line-head shape).
    """
    text = text[anchor:]
    depth = 0
    start = -1
    for i, ch in enumerate(text):
        if ch == "(":
            if depth == 0:
                start = i
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and start >= 0:
                inner = text[start + 1:i].strip()
                if not inner:
                    return 0
                # RR18-05: count TOP-LEVEL commas only — nested
                # calls, tuple/array literals, and defaulted tuples
                # (bar(1, 2), (1, 2), x=(1, 2)) each added phantom
                # parameters and masked the arity drift the probe
                # exists to detect. Brackets only: '<' stays OUT of
                # the depth set (a comparison arg 'a < b' would open
                # a phantom depth and drop its OWN top-level commas
                # — generic angle brackets are the documented
                # residual, same class as the RR17-63 stance). A
                # single trailing comma (python legal) is not a
                # separator.
                d = 0
                commas = 0
                for c in inner:
                    if c in "([{":
                        d += 1
                    elif c in ")]}" and d:
                        d -= 1
                    elif c == "," and d == 0:
                        commas += 1
                if inner.endswith(","):
                    commas = max(0, commas - 1)
                return 1 + commas
    return None


def observations_bearing_on(diffs: list[dict]) -> list[str]:
    """The bounded observations that bear on ANY live difference
    (deterministic targeting — irrelevant probes never run)."""
    kinds = {d["kind"] for d in diffs}
    return [obs for obs in OBSERVATIONS
            if any(k in BEARS_ON[obs] for k in kinds)]


def corroborate(outcome: ObservationOutcome,
                graph: HypothesisGraph) -> list[str]:
    """Apply POSITIVE observation evidence to the graph.

    FIND_MIGRATED_CALLERS with callers found upgrades every live
    INSUFFICIENT_EVIDENCE claim whose object symbol matches the
    observed evolved symbol to SUPPORTED (source names the probe;
    evidence dict carries the callers verbatim). FIND_TARGET_ERA_
    DECLARATION with a header declaration does the same. Nothing is
    ever downgraded; absence corroborates nothing (THE ABSENCE LAW).
    Returns the human-readable corroboration notes.
    """
    notes: list[str] = []
    if not outcome.found_any:
        notes.append(f"{outcome.observation}: nothing found — no effect "
                     "(absence is never proof of falsity)")
        return notes
    positive = outcome.observation in (
        OBS_FIND_MIGRATED_CALLERS, OBS_FIND_TARGET_ERA_DECLARATION)
    if not positive:
        notes.append(f"{outcome.observation}: {len(outcome.found)} site(s) "
                     "recorded as evidence (no claim upgrades)")
        return notes
    upgraded = 0
    contradicted = 0
    # RR24-77: the migration's OLD name — a supported migration
    # claim's SUBJECT. A DELETED claim carries the old name as its
    # obj, so the outcome.symbol (the NEW name) filter below could
    # never reach it; the second pass contradicts deletion on the
    # supported subject instead.
    supported_subjects: set[tuple[str, str]] = set()
    for h in graph.hypotheses:
        for cv in h.claims:
            if cv.verdict not in (VERDICT_INSUFFICIENT_EVIDENCE,
                                  VERDICT_SUPPORTED):
                continue  # already decided (a refuted claim stays refuted)
            if cv.claim.obj.symbol != outcome.symbol:
                continue
            cv.evidence[outcome.observation] = list(outcome.found)
            if cv.claim.predicate == "DELETED":
                # Positive existence evidence CONTRADICTS deletion (this
                # is positive counter-evidence, not absence) — callers or
                # a declaration of the symbol mean it was not deleted.
                cv.verdict = VERDICT_CONTRADICTED
                cv.source = f"{DETERMINISTIC}:{outcome.observation}"
                contradicted += 1
            elif cv.verdict == VERDICT_INSUFFICIENT_EVIDENCE:
                # Migration-direction claims upgrade on positive match.
                cv.verdict = VERDICT_SUPPORTED
                cv.source = f"{DETERMINISTIC}:{outcome.observation}"
                upgraded += 1
                supported_subjects.add(
                    (cv.claim.subject.repo_path,
                     cv.claim.subject.symbol))
    for h in graph.hypotheses:
        for cv in h.claims:
            if cv.claim.predicate != "DELETED":
                continue
            if cv.verdict in (VERDICT_CONTRADICTED,):
                continue
            if (cv.claim.subject.repo_path,
                    cv.claim.subject.symbol) in supported_subjects:
                # the symbol MIGRATED (positive evidence at the new
                # name) — the deletion claim is contradicted by the
                # same evidence that supported the migration.
                cv.evidence[outcome.observation] = list(outcome.found)
                cv.verdict = VERDICT_CONTRADICTED
                cv.source = f"{DETERMINISTIC}:{outcome.observation}"
                contradicted += 1
    notes.append(
        f"{outcome.observation}: upgraded {upgraded}, contradicted "
        f"{contradicted} claim(s) on {outcome.symbol!r} with positive "
        "repo evidence")
    return notes


def acquire_discriminating(observer: Observer, graph: HypothesisGraph,
                           *, symbol: str, evolved_symbol: str = "",
                           evolved_path: str = "",
                           client=None) -> tuple[ObservationOutcome,
                                                 list[str]]:
    """Acquire ONE discriminating observation for the graph's live
    differences. Decision-guided choice among the bearing observations
    when a ready client is supplied; deterministic first-bearing
    otherwise (fail-open — the B-arm acquires the same evidence, just
    without the choice). Returns (outcome, notes).
    """
    diffs = graph.unresolved_differences()
    bearing = observations_bearing_on(diffs)
    if not bearing:
        return (ObservationOutcome(observation="", symbol=symbol),
                ["no live differences — no discriminating observation "
                 "bears on this graph"])
    chosen = bearing[0]
    if client is not None and client.ready:
        from capybase.decisions import DecisionQuestion
        q = DecisionQuestion(
            text=("Which observation would best discriminate the "
                  "competing hypotheses?"),
            options=list(bearing), context=[
                f"unresolved differences: {d}" for d in diffs[:6]],
            allow_none=False, kind="choice",
        )
        from capybase.decisions import ask_question
        out = ask_question(client, q)
        if out.ok and out.answer is not None and out.answer.choice in bearing:
            chosen = out.answer.choice
    outcome = observer.observe(
        chosen, symbol=symbol, evolved_symbol=evolved_symbol,
        evolved_path=evolved_path)
    notes = corroborate(outcome, graph)
    return outcome, notes
