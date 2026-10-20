"""M15-3(c): the decision-guided investigation loop — NONE_MATCH is not
termination.

Composes the hypothesis graph (M15-3a) with the repo-origin search
expansion (M15-3b):

    screen initial candidates (SystemOne CHOICE among repo-origin
    candidates, NONE offered) — on NONE_MATCH, SystemOne picks the next
    bounded search STRATEGY (never invents one), Capybase expands the
    deterministic candidate search accordingly, and the NEW candidates
    are re-screened. A chosen correspondence becomes a
    decision-evidenced claim; exhaustion after the bounded rounds is an
    HONEST unresolved, never a fabricated match.

Fail-open everywhere: a missing/unreachable decision endpoint degrades
the loop to the deterministic B-mode (strategies in a fixed order,
candidates returned UNSCREENED — exactly the M15-10 B-arm behavior).
No oracle access anywhere; every symbol the loop ever considers
originated in a repository scan.

This module is the embryo of M15-8's centralized investigator — the
accumulated-state law lands there; here the loop is single-purpose.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable

from capybase.decisions import (
    NONE_OF_THE_ABOVE,
    QUESTION_VERSION,
    DecisionOutcome,
    DecisionQuestion,
    SystemOneClient,
)
from capybase.hypothesis import (
    DECISION,
    DETERMINISTIC,
    ClaimVerdict,
    EvolutionHypothesis,
    HypothesisGraph,
    claim_from_strings,
)
from capybase.observation import (
    OBS_CHECK_SIGNATURE_ARITY,
    _param_count,
)
from capybase.search_expansion import (
    EXPANSION_STRATEGIES,
    SearchExpander,
)

#: The honest-stop option offered alongside the strategies.
STOP_INVESTIGATING = "STOP_INVESTIGATING"

#: Deterministic strategy order for B-mode (no decision guidance) —
#: the M15-10 B-arm runs exactly this order.
B_MODE_STRATEGY_ORDER = (
    "moved_to_object", "signature_compatible", "wrapper",
    "original_callers", "receiver_ownership", "distributed",
)

MAX_ROUNDS_DEFAULT = 3


@dataclass
class Correspondence:
    """A chosen (or B-mode surfaced) evolved-entity correspondence."""

    symbol: str
    repo_path: str
    line: int
    line_text: str
    chosen_by: str          # DECISION | DETERMINISTIC
    strategy: str = ""      # the expansion that surfaced it ("" = initial)
    round_no: int = 0
    evolved_symbol: str = ""  # the candidate's own name when known


@dataclass
class InvestigationResult:
    rounds_used: int = 0
    correspondences: list[Correspondence] = field(default_factory=list)
    unresolved_symbols: list[str] = field(default_factory=list)
    strategies_tried: list[str] = field(default_factory=list)
    decisions_ok: int = 0
    decisions_failed: int = 0
    notes: list[str] = field(default_factory=list)
    graph: HypothesisGraph = field(default_factory=HypothesisGraph)

    @property
    def decision_guided(self) -> bool:
        return self.decisions_ok > 0


class InvestigationLoop:
    """Screen → (NONE_MATCH → strategy → expand) → re-screen."""

    def __init__(self, client: SystemOneClient,
                 expander: SearchExpander) -> None:
        self.client = client
        self.expander = expander

    # --- decision questions ------------------------------------------------
    def _screen_question(self, symbol: str, candidates: list[Correspondence],
                         context_lines: list[str]) -> DecisionQuestion:
        # Options ARE the candidates (repo-path:line:text); a valid
        # answer echoes one verbatim and maps back by equality — the
        # membership validation in the client does the arbitration.
        options = [f"{c.repo_path}:{c.line}:{c.line_text[:80]}"
                   for c in candidates]
        return DecisionQuestion(
            text=(f"Which candidate is the evolved form of "
                  f"{symbol!r}? Answer with the option text verbatim; "
                  f"choose the none option when no candidate matches."),
            options=options,
            context=context_lines[:12],
            allow_none=True, kind="choice", version=QUESTION_VERSION,
        )

    def _strategy_question(self, symbol: str,
                           tried: list[str]) -> DecisionQuestion:
        remaining = [s for s in EXPANSION_STRATEGIES if s not in tried]
        return DecisionQuestion(
            text=(f"No candidate matched {symbol!r}. Which bounded search "
                  f"strategy should expand the candidate set next? "
                  f"(STOP_INVESTIGATING when further search cannot help)"),
            options=remaining + [STOP_INVESTIGATING],
            context=[f"already tried: {', '.join(tried) or 'none'}"],
            allow_none=False, kind="choice", version=QUESTION_VERSION,
        )

    def _ask(self, q: DecisionQuestion) -> DecisionOutcome:
        out = self.client.ask(q)
        return out

    @property
    def _decide(self) -> bool:
        """Decision guidance available (a ready client)."""
        return self.client is not None and self.client.ready

    # --- the loop ------------------------------------------------------------
    def investigate(self, symbol: str,
                    initial: list[Correspondence],
                    *, subject_path: str,
                    max_rounds: int = MAX_ROUNDS_DEFAULT,
                    context_lines: list[str] | None = None,
                    ) -> InvestigationResult:
        res = InvestigationResult()
        candidates = list(initial)
        seen: set[tuple[str, int]] = {(c.repo_path, c.line) for c in initial}
        tried: list[str] = []
        context = list(context_lines or [])

        for round_no in range(1, max_rounds + 1):
            res.rounds_used = round_no

            # 1) screen (decision-guided); fail-open -> B-mode surfaces
            # all. With NO candidates there is nothing to screen — skip
            # straight to strategy selection (asking an empty-options
            # question is a protocol error that would masquerade as a
            # decision failure and wrongly abandon guidance).
            if self._decide and candidates:
                out = self._ask(self._screen_question(symbol, candidates,
                                                      context))
                if out.ok and out.answer is not None:
                    res.decisions_ok += 1
                    if out.answer.choice == NONE_OF_THE_ABOVE:
                        res.notes.append(
                            f"round {round_no}: NONE_MATCH (not termination)")
                    else:
                        texts = [
                            f"{c.repo_path}:{c.line}:{c.line_text[:80]}"
                            for c in candidates]
                        if out.answer.choice in texts:
                            chosen = candidates[
                                texts.index(out.answer.choice)]
                            chosen.chosen_by = DECISION
                            chosen.round_no = round_no
                            res.correspondences.append(chosen)
                            self._add_claim(res, subject_path, symbol,
                                            chosen)
                            return res
                        res.notes.append(
                            f"round {round_no}: screen answer did not echo "
                            f"an offered option: {out.answer.choice!r}")
                else:
                    res.decisions_failed += 1
                    res.notes.append(
                        f"round {round_no}: decision unavailable "
                        f"({out.error}) — B-mode fallback")
                    return self._b_mode(res, symbol, subject_path,
                                        candidates, tried, round_no, seen)
            elif not self._decide:
                # B-mode: no decision endpoint configured at all (or an
                # explicitly-None client — the seat's deterministic arm)
                return self._b_mode(res, symbol, subject_path,
                                    candidates, tried, round_no, seen)

            # 2) NONE_MATCH -> pick the next strategy (decision-guided;
            #    STOP honest). Fail-open -> deterministic order.
            strat_out = self._ask(self._strategy_question(symbol, tried))
            strategy = None
            if strat_out.ok and strat_out.answer is not None:
                res.decisions_ok += 1
                choice = strat_out.answer.choice
                if choice == STOP_INVESTIGATING:
                    res.notes.append(
                        f"round {round_no}: decision chose honest stop")
                    break
                if choice in EXPANSION_STRATEGIES:
                    strategy = choice
            if strategy is None:
                if not strat_out.ok:
                    res.decisions_failed += 1
                remaining = [s for s in B_MODE_STRATEGY_ORDER
                             if s not in tried]
                if not remaining:
                    res.notes.append(
                        f"round {round_no}: strategy budget exhausted "
                        "(honest unresolved)")
                    break
                strategy = remaining[0]
                res.notes.append(
                    f"round {round_no}: deterministic strategy order "
                    f"picked {strategy}")

            # 3) expand deterministically and re-screen the NEW candidates
            tried.append(strategy)
            res.strategies_tried.append(strategy)
            expansion = self.expander.expand(strategy, symbol)
            new = [Correspondence(symbol=symbol,
                                  repo_path=h.anchor.repo_path,
                                  line=h.anchor.line or 1,
                                  line_text=h.line_text,
                                  chosen_by=DETERMINISTIC,
                                  strategy=strategy, round_no=round_no,
                                  evolved_symbol=h.anchor.symbol)
                   for h in expansion.hits
                   if (h.anchor.repo_path, h.anchor.line) not in seen]
            for c in new:
                seen.add((c.repo_path, c.line))
            res.notes.append(
                f"round {round_no}: {strategy} surfaced {len(new)} new "
                f"candidate(s)")
            candidates = new

        if not res.correspondences:
            res.unresolved_symbols.append(symbol)
        return res

    # --- B-mode (the M15-10 B-arm shape) --------------------------------------
    def _b_mode(self, res: InvestigationResult, symbol: str,
                subject_path: str, candidates: list[Correspondence],
                tried: list[str], round_no: int,
                seen: set[tuple[str, int]]) -> InvestigationResult:
        """No decision guidance: surface candidates unscreened, walking
        the deterministic strategy order once. The B-arm of M15-10."""
        for c in candidates:
            c.chosen_by = DETERMINISTIC
            c.round_no = round_no
            res.correspondences.append(c)
            self._add_claim(res, subject_path, symbol, c)
        for strategy in B_MODE_STRATEGY_ORDER:
            if strategy in tried:
                continue
            res.strategies_tried.append(strategy)
            expansion = self.expander.expand(strategy, symbol)
            new = [Correspondence(symbol=symbol,
                                  repo_path=h.anchor.repo_path,
                                  line=h.anchor.line or 1,
                                  line_text=h.line_text,
                                  chosen_by=DETERMINISTIC, strategy=strategy,
                                  round_no=round_no,
                                  evolved_symbol=h.anchor.symbol)
                   for h in expansion.hits
                   if (h.anchor.repo_path, h.anchor.line) not in seen]
            for c in new:
                seen.add((c.repo_path, c.line))
                res.correspondences.append(c)
                self._add_claim(res, subject_path, symbol, c)
        if not res.correspondences:
            res.unresolved_symbols.append(symbol)
        res.notes.append("B-mode: candidates surfaced unscreened "
                         "(decision guidance unavailable)")
        return res

    # --- hypothesis-graph feed --------------------------------------------------
    def _add_claim(self, res: InvestigationResult, subject_path: str,
                   symbol: str, c: Correspondence) -> None:
        """A chosen correspondence becomes a decision-/deterministic-
        evidenced MOVED_TO claim (evidence verbatim) — and, via the
        deterministic arity probe, possibly a SECOND interacting claim
        (ARGUMENT_ADDED / ARGUMENT_REMOVED) composed into the SAME
        hypothesis: the combined-migration shape (>=2 interacting
        transformations in ONE story)."""
        claim = claim_from_strings(
            subject_path, symbol, "MOVED_TO", c.repo_path,
            c.evolved_symbol or symbol,
            statement=c.line_text[:200])
        cv = ClaimVerdict(
            claim=claim,
            verdict="SUPPORTED" if c.chosen_by == DECISION else
            "INSUFFICIENT_EVIDENCE",
            source=c.chosen_by,
            evidence={"repo_path": c.repo_path, "line": c.line,
                      "line_text": c.line_text, "strategy": c.strategy,
                      "round": c.round_no},
        )
        claims = [cv]
        claims.extend(self._arity_claims(symbol, c))
        res.graph.add(EvolutionHypothesis(claims,
                     label=f"correspondence:{symbol}"))

    def _arity_claims(self, symbol: str,
                      c: Correspondence) -> list[ClaimVerdict]:
        """The deterministic arity diff between the chosen evolved
        definition and the old-form call sites — the second interacting
        transformation when the migration also changed the signature.
        Deterministic BOTH modes (B gets it too; only the SELECTION is
        the decision's). Unchanged or ambiguous arity adds nothing."""
        # Only a DEFINITION-shaped line carries a signature to compare —
        # caller/wrapper/decl correspondences are call or decl lines and
        # comparing their parameter lists would manufacture claims about
        # the wrong symbol (a false ARGUMENT_ADDED on an unrelated def).
        evolved = c.evolved_symbol or symbol
        if not _looks_like_definition(c.line_text, evolved):
            return []
        def_arity = _param_count(c.line_text)
        if def_arity is None:
            return []
        calls = self.expander.expand("original_callers", symbol)
        old_arities = sorted({_param_count(h.line_text) for h in calls.hits
                              if _param_count(h.line_text) is not None})
        if not old_arities:
            return []
        old_site = calls.hits[0]
        if def_arity > max(old_arities):
            predicate = "ARGUMENT_ADDED"
        elif def_arity < min(old_arities):
            predicate = "ARGUMENT_REMOVED"
        else:
            return []
        claim = claim_from_strings(
            c.repo_path, evolved, predicate,
            old_site.anchor.repo_path, symbol,
            statement=(f"definition takes {def_arity} argument(s) where "
                       f"old call sites pass {old_arities}"))
        return [ClaimVerdict(
            claim=claim, verdict="SUPPORTED",
            source=f"{DETERMINISTIC}:{OBS_CHECK_SIGNATURE_ARITY}",
            evidence={"definition_arity": def_arity,
                      "old_call_arities": old_arities,
                      "definition_site": [c.repo_path, c.line],
                      "old_site": [old_site.anchor.repo_path,
                                   old_site.anchor.line]},
        )]


def _looks_like_definition(line_text: str, symbol: str) -> bool:
    """Definition-shaped: optional return-type chunk + optional
    qualifier, then the SYMBOL opening its parameter list at the line
    head (the same shape moved_to_object scans for; qualified CALL
    statements ending in ';' are excluded)."""
    import re as _re
    rx = (rf"^(?:[A-Za-z_][\w:<>,*&\s]+?)?(?:[\w:<>,\s]*::)?"
          rf"{_re.escape(symbol)}\s*\(")
    return bool(_re.match(rx, line_text)) and not line_text.rstrip().endswith(";")


# --- the resolve-seat glue (M15-5 first live milestone) -----------------------

#: Definition-shaped symbol extraction for the SEED — the first
#: definition name in the unit's sides (replayed side first: it is the
#: incoming evolution). Reuses the expansion layer's shape; repo-origin.
_SEED_DEF_RX = re.compile(
    r"^(?:[A-Za-z_][\w:<>,*&\s]+?)?(?:[\w:<>,\s]*::)?"
    r"([A-Za-z_]\w*)\s*\(([^)]*)\)")


def _seed_symbol(unit) -> str:
    """The unit's seed symbol, or ''. Priority: the structural layer's
    ENCLOSING_SYMBOL (computed for the whole file — present even when
    the unit is a body fragment with no definition head of its own),
    then the first definition-shaped line in the unit's sides (the
    REPLAYED side leads: it is the incoming evolution). Call statements
    (trailing ';') are not seeds. Qualified names seed by their LAST
    segment (the scanners match bare definitions)."""
    enc = (getattr(unit, "enclosing_symbol", None) or "").strip()
    if enc:
        return enc.split("::")[-1].strip()
    for side in (getattr(unit, "replayed", None),
                 getattr(unit, "current", None)):
        text = getattr(side, "text", "") or ""
        for line in text.splitlines():
            s = line.strip()
            if s.endswith(";"):
                continue
            m = _SEED_DEF_RX.match(s)
            if m and m.group(1) and len(m.group(1)) > 2:
                return m.group(1).split("::")[-1]
    return ""


def investigation_seat(unit, worktree_root: str,
                       client: SystemOneClient | None = None,
                       journal=None, *, step: int | None = None,
                       cache: dict | None = None,
                       max_rounds: int = 2) -> str:
    """THE FIRST LIVE MILESTONE SEAT: one investigation per unit, wired
    by the orchestrator into the ContextBuilder.

    Laws at the seat: (1) ADVISORY ONLY — the return value is rendered
    prompt data, never an instruction; the landing gates keep all
    authority. (2) NO ORACLE — the loop sees the WORKTREE and the
    unit's own sides, nothing else. (3) FAIL-OPEN — any fault yields ""
    (the prompt is unchanged; the builder's try/except is the outer
    belt). (4) ONCE PER UNIT — a per-call cache dict memoizes by unit
    id so retries do not re-run the investigation (the ACCUMULATED-
    state law lands with M15-8; this is its per-unit seed).

    Returns the rendered brief ("" when no seed, no correspondences,
    or the strategy is UNKNOWN — an uninformed brief is noise).
    """
    # Memoization key: the unit's REAL id when it has one. A bare
    # id(unit) fallback is FORBIDDEN — CPython reuses ids after GC, so
    # a later unit could inherit a dead unit's brief (wrong-symbol
    # evidence in a prompt). Units without a stable id simply skip the
    # cache (correctness over memoization).
    unit_id = (getattr(unit, "unit_id", None)
               or getattr(unit, "id", None) or None)
    use_cache = cache is not None and unit_id is not None
    if use_cache and unit_id in cache:
        hit = cache[unit_id]
        return hit.brief if isinstance(hit, SeatState) else hit
    symbol = _seed_symbol(unit)
    subject_path = getattr(unit, "path", "") or ""
    if not symbol or not subject_path:
        _seat_decline(journal, "no_seed" if not symbol else "no_path",
                      subject_path, step)
        if use_cache:
            cache[unit_id] = ""
        return ""
    try:
        expander = SearchExpander(worktree_root)
        loop = InvestigationLoop(client, expander)
        res = loop.investigate(symbol, [], subject_path=subject_path,
                               max_rounds=max_rounds)
    except Exception as exc:  # noqa: BLE001 - fail-open at the seat
        _seat_decline(journal, f"investigation_fault:{type(exc).__name__}",
                      subject_path, step)
        if use_cache:
            cache[unit_id] = ""
        return ""
    strategy = None
    try:
        from capybase.repair_strategy import (
            STRATEGY_UNKNOWN, synthesize_from_graph)
        strategy = synthesize_from_graph(res.graph)
    except Exception:  # noqa: BLE001 - fail-open at the seat
        strategy = None
    brief = ""
    if strategy is not None and strategy.kind != STRATEGY_UNKNOWN:
        from capybase.repair_strategy import render_brief
        brief = render_brief(strategy)
    if journal is not None:
        try:
            journal.emit(
                "semantic_investigation",
                {"symbol": symbol,
                 "mode": ("decision" if (client is not None
                                         and client.ready) else "b_mode"),
                 "rounds": res.rounds_used,
                 "decisions_ok": res.decisions_ok,
                 "decisions_failed": res.decisions_failed,
                 "strategies_tried": res.strategies_tried,
                 "correspondences": [
                     {"repo_path": c.repo_path, "line": c.line,
                      "chosen_by": c.chosen_by, "strategy": c.strategy}
                     for c in res.correspondences],
                 "strategy_kind": strategy.kind if strategy else None,
                 "brief_rendered": bool(brief),
                 "subject_path": subject_path},
                step_index=step, path=subject_path)
        except Exception:  # noqa: BLE001 - telemetry never fatal
            pass
    if use_cache:
        cache[unit_id] = SeatState(graph=res.graph, strategy=strategy,
                                   brief=brief)
    return brief


@dataclass
class SeatState:
    """The per-unit investigation state the retry path revises (the
    M15-8 accumulated-state seed: the graph, the strategy it produced,
    and the brief currently served to prompts)."""

    graph: "HypothesisGraph"
    strategy: object | None = None
    brief: str = ""
    revisions: int = 0


def investigation_seat_revise(unit, failure_messages: list[str],
                              cache: dict, journal=None,
                              *, step: int | None = None):
    """THE M15-7 RETRY HOOK: a failed attempt becomes a COUNTEREXAMPLE
    to the seat's hypothesis — the graph revises (the attribution law),
    the strategy revises materially, and the cached BRIEF becomes the
    revised one, so the retry's next context build serves it
    automatically. The EXISTING CEGIS budget authorizes the retry;
    this hook only revises what the retry SAYS.

    No cached state (the unit never investigated, declined, or the
    flag was off at attempt 0) -> a clean no-op returning None.
    """
    unit_id = (getattr(unit, "unit_id", None)
               or getattr(unit, "id", None) or None)
    state = cache.get(unit_id) if unit_id else None
    if not isinstance(state, SeatState) or state.strategy is None:
        return None
    from capybase.repair_strategy import render_brief, revise_strategy
    from capybase.revision import (
        Counterexample, claims_for_strategy, revise)
    implicated = claims_for_strategy(state.strategy, state.graph)
    if not implicated:
        return None
    cx = Counterexample(
        strategy_kind=state.strategy.kind,
        failure_signals=[m for m in failure_messages if m],
        attempt_no=state.revisions + 1,
        implicated_identities=implicated)
    revision = revise(state.graph, cx)
    state.strategy = revise_strategy(state.strategy, revision,
                                     graph=state.graph)
    state.brief = render_brief(state.strategy)
    state.revisions += 1
    if journal is not None:
        try:
            journal.emit(
                "semantic_investigation_revised",
                {"revisions": state.revisions,
                 "kind_after": state.strategy.kind,
                 "refuted": revision.refuted_any,
                 "changes": len(revision.changes),
                 "missing_facts": len(revision.missing_facts),
                 "successor_reentry": len(revision.successor_reentry),
                 "ops_after": len(state.strategy.operations),
                 "path": getattr(unit, "path", None)},
                step_index=step, path=getattr(unit, "path", None))
        except Exception:  # noqa: BLE001 - telemetry never fatal
            pass
    return revision


def _seat_decline(journal, reason: str, path: str,
                  step: int | None) -> None:
    """The observability rule: a declining seat must SAY SO — a silent
    decline is indistinguishable from a broken seat in the field."""
    if journal is None:
        return
    try:
        journal.emit("semantic_investigation", {
            "declined": reason, "path": path or None,
        }, step_index=step, path=path or None)
    except Exception:  # noqa: BLE001 - telemetry never fatal
        pass
