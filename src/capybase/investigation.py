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
    Observer,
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
            if self.client.ready and candidates:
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
            elif not self.client.ready:
                # B-mode: no decision endpoint configured at all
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
