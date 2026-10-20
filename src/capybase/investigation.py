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
    VERDICT_CONTRADICTED,
    VERDICT_INSUFFICIENT_EVIDENCE,
    VERDICT_SUPPORTED,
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
    _RET_TYPE_CHUNK,
    EXPANSION_STRATEGIES,
    SearchExpander,
)

#: The honest-stop option offered alongside the strategies.
STOP_INVESTIGATING = "STOP_INVESTIGATING"

#: The chosen_by marker for a choice the claim confirmation
#: second-guessed (blocks the registry; composes INSUFFICIENT). One
#: constant, three read sites — the string-drift class stays dead.
DECISION_CONTRADICTED = "decision:contradicted"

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
    #: C5: the claim-confirmation verdict marked the choice
    confirmed: bool = False
    #: C5: the confirmation answered INSUFFICIENT — doubt, not refusal
    doubted: bool = False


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
                 expander: SearchExpander,
                 *, unit_key: str = "session") -> None:
        self.client = client
        self.expander = expander
        #: the budget accounting key threaded to every ask (the shared
        #: ask_question path; ignored by bare clients, budgeted by the
        #: CachedClient chokepoint)
        self.unit_key = unit_key

    # --- decision questions ------------------------------------------------
    #: The screen's option ceiling — a real tree can surface dozens of
    #: definitions (duckdb: every file defining the symbol); an
    #: uncapped list would blow the client's option guard and abstain
    #: the screen exactly where screening matters. Deterministic cap
    #: (scan order), with the truncation DISCLOSED in the state.
    SCREEN_OPTION_CAP = 12

    #: C1 (the query-usefulness plan): the purpose line that converts
    #: an inference into a stated criterion.
    PURPOSE_FRAMING = ("the REPLAYED side is the incoming evolution; "
                       "the evolved form should be consistent with its "
                       "owner and signature")

    def _screen_question(self, symbol: str, candidates: list[Correspondence],
                         context_lines: list[str]) -> DecisionQuestion:
        # Keys are TERSE stable handles (repo-path:line — the echo the
        # membership validation maps back); the CRITERIA DESCRIPTIONS
        # carry the actual evidence (the definition line + the evolved
        # name) — the decision model reads descriptions, not our
        # handles (S30-226: the questions were informationally
        # starved; state carried nothing and criteria were
        # self-referential).
        context = [self.PURPOSE_FRAMING] + list(context_lines[:11])
        keys = [f"{c.repo_path}:{c.line}" for c in candidates]
        descriptions = {
            f"{c.repo_path}:{c.line}": (
                f"{_site_marker(c.repo_path)} {c.repo_path}:{c.line}: "
                f"{c.line_text[:150]}")
            for c in candidates}
        if len(keys) > self.SCREEN_OPTION_CAP:
            context.append(
                f"NOTE: {len(keys)} candidates surfaced; the list "
                f"below is the first {self.SCREEN_OPTION_CAP} in "
                "deterministic scan order — answer NONE if the evolved "
                "form is not among them.")
            keys = keys[:self.SCREEN_OPTION_CAP]
        return DecisionQuestion(
            text=(f"Which candidate is the evolved form of "
                  f"{symbol!r}? Answer with the option key verbatim; "
                  f"choose the none option when no candidate matches."),
            options=keys,
            criteria_descriptions=descriptions,
            context=context,
            allow_none=True, kind="choice", version=QUESTION_VERSION,
        )

    #: Plain-language descriptions for the strategies — the decision
    #: model does not know our internal vocabulary.
    STRATEGY_DESCRIPTIONS = {
        "moved_to_object": (
            "the symbol now lives on a different class/owner — scan "
            "for its definition anywhere in the tree"),
        "signature_compatible": (
            "the symbol was renamed with slight drift — scan for "
            "near-name definitions (edit distance <= 2)"),
        "wrapper": (
            "a wrapper now wraps the old form — scan for calls of the "
            "symbol inside other bodies"),
        "distributed": (
            "the logic was distributed — scan for methods on the same "
            "receiver data"),
        "removed": (
            "the symbol may be gone — verify whether any occurrence "
            "remains anywhere"),
        "receiver_ownership": (
            "the receiver changed owner — scan for the declaration "
            "lines of the variables calling the symbol"),
        "original_callers": (
            "list the old form's remaining call sites — the migration "
            "to-do list"),
        STOP_INVESTIGATING: (
            "further search cannot help — stop and report honestly"),
    }

    def _strategy_question(self, symbol: str, tried: list[str],
                           context_lines: list[str] | None = None,
                           rejected: list[str] | None = None,
                           ) -> DecisionQuestion:
        # S30-232: the strategy chooser was the one question flying
        # BLIND — framing + already-tried only, no code. It now carries
        # the same unit evidence the screen saw, plus the candidate
        # keys already rejected as the evolved form (the strongest
        # signal for NOT re-picking a strategy whose shape was shown
        # and declined).
        remaining = [s for s in EXPANSION_STRATEGIES if s not in tried]
        options = remaining + [STOP_INVESTIGATING]
        context = ([self.PURPOSE_FRAMING]
                   + list(context_lines or [])[:11])
        if rejected:
            keep = [r for r in rejected if r][-6:]
            context.append(
                f"already rejected as the evolved form "
                f"({len(rejected)} site(s)): {', '.join(keep)}")
        context.append(f"already tried: {', '.join(tried) or 'none'}")
        return DecisionQuestion(
            text=(f"No candidate matched {symbol!r}. Which bounded search "
                  f"strategy should expand the candidate set next?"),
            options=options,
            criteria_descriptions={
                s: self.STRATEGY_DESCRIPTIONS.get(
                    s, self.STRATEGY_DESCRIPTIONS[STOP_INVESTIGATING]
                    if s == STOP_INVESTIGATING else s)
                for s in options},
            context=context,
            allow_none=False, kind="choice", version=QUESTION_VERSION,
        )

    def _ask(self, q: DecisionQuestion) -> DecisionOutcome:
        from capybase.decisions import ask_question
        return ask_question(self.client, q, unit_key=self.unit_key)

    @property
    def _decide(self) -> bool:
        """Decision guidance available (a ready client)."""
        return self.client is not None and self.client.ready

    def initial_candidates(self, symbol: str,
                           ) -> list[Correspondence]:
        """The canonical FIRST expansion (moved_to_object —
        deterministic, free) so round 1 SCREENS real candidates
        instead of asking the endpoint to pick a strategy blind (the
        trial-2 smoke find: a blind strategy pick chose
        signature_compatible, which by definition excludes the
        exact-name candidates, and the screen never got any)."""
        try:
            res = self.expander.expand("moved_to_object", symbol)
        except Exception:  # noqa: BLE001 - best-effort
            return []
        return [Correspondence(
            symbol=symbol, repo_path=h.anchor.repo_path,
            line=h.anchor.line or 1, line_text=h.line_text,
            chosen_by=DETERMINISTIC, evolved_symbol=h.anchor.symbol)
            for h in res.hits]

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
        rejected: list[str] = []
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
                    texts = [f"{c.repo_path}:{c.line}"
                             for c in candidates]
                    if out.answer.choice == NONE_OF_THE_ABOVE:
                        res.notes.append(
                            f"round {round_no}: NONE_MATCH (not termination)")
                        rejected.extend(texts)
                    else:
                        if out.answer.choice in texts:
                            chosen = candidates[
                                texts.index(out.answer.choice)]
                            chosen.chosen_by = DECISION
                            chosen.round_no = round_no
                            # C5: ONE claim-confirmation ask before the
                            # choice composes — the verdict GATES it
                            # (decisions are evidence, never authority:
                            # SUPPORTED composes as today; CONTRADICTED
                            # composes INSUFFICIENT and blocks the
                            # registry; INSUFFICIENT composes doubt).
                            verdict = self._confirm_choice(
                                subject_path, symbol, chosen, context)
                            if verdict == VERDICT_CONTRADICTED:
                                chosen.chosen_by = DECISION_CONTRADICTED
                            elif verdict == VERDICT_SUPPORTED:
                                chosen.confirmed = True
                            elif verdict == VERDICT_INSUFFICIENT_EVIDENCE:
                                chosen.doubted = True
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
            #    STOP honest). Fail-open -> deterministic order. The
            #    chooser sees the unit evidence + the rejected keys.
            strat_out = self._ask(self._strategy_question(
                symbol, tried, context, rejected))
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
            statement=c.line_text[:200], obj_line=c.line)
        contradicted = (getattr(c, "chosen_by", "")
                        == DECISION_CONTRADICTED)
        doubted = getattr(c, "doubted", False)
        cv = ClaimVerdict(
            claim=claim,
            verdict=(VERDICT_SUPPORTED if (c.chosen_by == DECISION
                                           and not contradicted
                                           and not doubted) else
                     VERDICT_INSUFFICIENT_EVIDENCE),
            source=("decision:claim_confirmation"
                    if getattr(c, "confirmed", False)
                    else c.chosen_by),
            evidence={"repo_path": c.repo_path, "line": c.line,
                      "line_text": c.line_text, "strategy": c.strategy,
                      "round": c.round_no},
        )
        claims = [cv]
        claims.extend(self._arity_claims(symbol, c))
        res.graph.add(EvolutionHypothesis(claims,
                     label=f"correspondence:{symbol}"))

    def _confirm_choice(self, subject_path: str, symbol: str,
                        chosen: Correspondence,
                        context_lines: list[str]) -> str | None:
        """C5: the post-choice claim confirmation (one ask, client
        ready only). Returns the verdict string or None (no ask)."""
        if not self._decide or self.client is None:
            return None
        try:
            from capybase.decisions import (
                CLAIM_VERSION, ComponentClaim, DecisionQuestion,
                SourceAnchor)
            # the chosen site's region from the worktree (±3 lines)
            region: list[str] = []
            try:
                f = self.expander.root / chosen.repo_path
                if f.is_file():
                    fl = f.read_text(
                        encoding="utf-8", errors="replace").split("\n")
                    lo = max(0, (chosen.line or 1) - 4)
                    hi = min(len(fl), (chosen.line or 1) + 3)
                    region = [l.strip() for l in fl[lo:hi] if l.strip()]
            except Exception:  # noqa: BLE001 - best-effort evidence
                region = []
            evidence = region[:6] + [
                c for c in (context_lines or []) if "REPLAYED" in c][:2]
            claim = ComponentClaim(
                subject=SourceAnchor(repo_path=subject_path,
                                     symbol=symbol),
                predicate="MOVED_TO",
                obj=SourceAnchor(repo_path=chosen.repo_path,
                                 symbol=chosen.evolved_symbol or symbol,
                                 line=chosen.line),
                statement=chosen.line_text[:200])
            q = DecisionQuestion(
                text=(f"Is the claim that {symbol!r} moved to "
                      f"{(chosen.evolved_symbol or symbol)!r} at "
                      f"{chosen.repo_path}:{chosen.line} supported by "
                      f"the evidence?"),
                options=[], kind="claim", version=CLAIM_VERSION,
                # S30-232: the framing rides here too — the evidence
                # lines use the 'REPLAYED side' tag, and this is the
                # one question that never defined it
                context=[self.PURPOSE_FRAMING],
                claim=claim, evidence_lines=evidence,
                anchor=SourceAnchor(repo_path=subject_path,
                                    symbol=symbol))
            out = self.client.ask(q, unit_key=self.unit_key)
            if out.ok and out.answer is not None:
                return out.answer.choice
        except Exception:  # noqa: BLE001 - confirmation never fatal
            return None
        return None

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
    rx = (rf"^(?:{_RET_TYPE_CHUNK})?(?:[\w:<>,\s]*::)?"
          rf"{_re.escape(symbol)}\s*\(")
    return bool(_re.match(rx, line_text)) and not line_text.rstrip().endswith(";")


# --- the resolve-seat glue (M15-5 first live milestone) -----------------------

#: Definition-shaped symbol extraction for the SEED — the first
#: definition name in the unit's sides (replayed side first: it is the
#: incoming evolution). Reuses the expansion layer's shape; repo-origin.
_SEED_DEF_RX = re.compile(
    rf"^(?:{_RET_TYPE_CHUNK})?(?:[\w:<>,\s]*::)?"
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
        res = loop.investigate(
            symbol, loop.initial_candidates(symbol),
            subject_path=subject_path,
            context_lines=_unit_evidence_lines(unit, symbol),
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


# --- M15-8: the CENTRALIZED investigator ----------------------------------------

def _seed_symbol_v2(unit) -> str:
    """Multi-source seed (the S30-206 finding): the structural layer's
    enclosing_symbol, then structural_metadata's enclosing_node_
    signature, then the sides' first definition head. Qualified names
    seed by their bare segment; call statements are not seeds."""
    enc = (getattr(unit, "enclosing_symbol", None) or "").strip()
    if enc:
        return enc.split("::")[-1].strip()
    meta = getattr(unit, "structural_metadata", None) or {}
    sig = (meta.get("enclosing_node_signature") or "").strip()
    if sig:
        m = re.match(rf"\s*(?:{_RET_TYPE_CHUNK})?"
                     r"(?:[\w:<>,\s]*::)?([A-Za-z_]\w*)\s*\(", sig)
        if m and m.group(1) and len(m.group(1)) > 2:
            return m.group(1).split("::")[-1]
    return _seed_symbol(unit)


class CentralInvestigator:
    """ONE investigator per case — the ACCUMULATED state (M15-8).

    The law: never restart the same semantic investigation. Units in
    the same case SHARE the hypothesis graph and a correspondence
    registry — a correspondence chosen for one unit's seed serves
    every other unit with the same seed (zero re-scans, zero re-asks,
    zero re-expansions), and a counterexample from ANY unit's failed
    repair revises the SHARED graph (the next brief any unit receives
    reflects it).

    NO-ORACLE BY CONSTRUCTION: the constructor takes a worktree root
    and (optionally) a decision client — there is no parameter through
    which oracle text, flight artifacts, or anything outside the
    working tree could enter.

    FABRIC-SHAPED RECORDS: every chosen correspondence and every
    counterexample revision emits an EvidenceRecord.to_dict() into the
    journal event (the audit surface; store integration is the
    registered follow-up).
    """

    def __init__(self, worktree_root: str, client=None,
                 journal=None) -> None:
        self.worktree_root = worktree_root
        self.client = client
        self.journal = journal
        self.graph = HypothesisGraph()
        #: seed symbol -> chosen Correspondence (the registry; the
        #: never-restart law's index)
        self.registry: dict[str, Correspondence] = {}
        self.unit_states: dict[str, SeatState] = {}
        self._file_briefs: dict[str, str] = {}
        #: C2: recent counterexample signals per path — the next
        #: question's state carries the compiler errors that named
        #: the drifted symbol (the era-drift six's best evidence).
        self.recent_signals: dict[str, list[str]] = {}
        #: F1b: offered seeds per path (the residual/arity sources) —
        #: consulted BEFORE unit extraction, answering the no-seed
        #: decline exactly where the unresolved correspondences are.
        self.seed_queue: dict[str, list[dict]] = {}
        self.investigations = 0

    def offer_seed(self, path: str, symbol: str, *,
                   source: str, note: str = "") -> None:
        """A structural signal (a patch_map residual, an arity pair)
        offers a seed for a path. Idempotent per (symbol, source)."""
        if not path or not symbol:
            return
        entries = self.seed_queue.setdefault(path, [])
        if any(e["symbol"] == symbol and e["source"] == source
               for e in entries):
            return
        entries.append({"symbol": symbol, "source": source,
                        "note": note})

    def _queued_seed(self, path: str) -> str:
        """The first offered symbol for a path ('' when none)."""
        for e in self.seed_queue.get(path, ()):
            if e.get("symbol"):
                return e["symbol"]
        return ""

    # --- the seat ---------------------------------------------------------
    def brief_for(self, unit, *, step: int | None = None) -> str:
        unit_id = (getattr(unit, "unit_id", None)
                   or getattr(unit, "id", None) or None)
        if unit_id is not None and unit_id in self.unit_states:
            return self.unit_states[unit_id].brief
        subject_path = getattr(unit, "path", "") or ""
        symbol = _seed_symbol_v2(unit) or self._queued_seed(subject_path)
        if not symbol or not subject_path:
            # NOT memoized: a decline is queue-sensitive (a later
            # offer_seed on this path must be able to answer it), and
            # the re-extraction is a cheap regex on the next build.
            self._decline(unit, unit_id, "no_seed" if not symbol
                          else "no_path", step)
            return ""
        cached_branch = False
        chosen = self.registry.get(symbol)
        if chosen is not None:
            cached_branch = True
            # NEVER RESTART: the registry serves the accumulated
            # correspondence; only the arity composition re-runs (it is
            # per-site deterministic, no decisions).
            self._compose(subject_path, symbol, chosen)
            res = InvestigationResult()
            res.correspondences.append(chosen)
        else:
            loop = InvestigationLoop(
                self.client, SearchExpander(self.worktree_root),
                unit_key=unit_id or "session")
            try:
                res = loop.investigate(
                    symbol, loop.initial_candidates(symbol),
                    subject_path=subject_path,
                    context_lines=(
                        _unit_evidence_lines(unit, symbol)
                        + [f"recent failure evidence:\n{s}"
                           for s in self.recent_signals.get(
                               subject_path, [])[:3]]),
                    max_rounds=2)
            except Exception as exc:  # noqa: BLE001 - fail-open
                self._decline(unit, unit_id,
                              f"investigation_fault:{type(exc).__name__}",
                              step)
                return ""
            self.investigations += 1
            for c in res.correspondences:
                if c.chosen_by == DECISION:
                    # (a CONTRADICTED choice carries DECISION_CONTRADICTED,
                    # which fails this equality — no registry entry)
                    self.registry[symbol] = c
                # every correspondence composes into the SHARED graph
                self._compose(subject_path, symbol, c)
        strategy = None
        brief = ""
        try:
            from capybase.repair_strategy import (
                STRATEGY_UNKNOWN, synthesize_from_graph)
            strategy = synthesize_from_graph(self.graph)
            if strategy is not None and strategy.kind != STRATEGY_UNKNOWN:
                from capybase.repair_strategy import render_brief
                brief = render_brief(strategy)
        except Exception:  # noqa: BLE001 - fail-open
            strategy, brief = None, ""
        self._journal_event(step, subject_path, symbol, res,
                            cached=cached_branch,
                            brief_rendered=bool(brief))
        state = SeatState(graph=self.graph, strategy=strategy, brief=brief)
        if unit_id is not None:
            self.unit_states[unit_id] = state
        return brief

    def _compose(self, subject_path: str, symbol: str,
                 chosen: Correspondence) -> None:
        """Compose the correspondence's claims (incl. the deterministic
        arity probe) into the SHARED graph — identical shapes to
        InvestigationLoop._add_claim, targeted at self.graph. A
        correspondence already composed (same evolved site) is skipped:
        the registry serving multiple units must not stack duplicate
        single-claim hypotheses."""
        site = (chosen.repo_path, chosen.line)
        for h in self.graph.hypotheses:
            for cv in h.claims:
                if (cv.claim.predicate == "MOVED_TO"
                        and (cv.claim.obj.repo_path,
                             cv.claim.obj.line) == site):
                    return
        loop = InvestigationLoop(self.client,
                                 SearchExpander(self.worktree_root))
        holder = InvestigationResult()
        holder.graph = self.graph
        loop._add_claim(holder, subject_path, symbol, chosen)

    def _decline(self, unit, unit_id, reason, step):
        if self.journal is not None:
            try:
                self.journal.emit("semantic_investigation", {
                    "declined": reason,
                    "path": getattr(unit, "path", None)},
                    step_index=step)
            except Exception:  # noqa: BLE001
                pass

    def _journal_event(self, step, subject_path, symbol, res, *,
                       cached, brief_rendered=False):
        if self.journal is None:
            return
        try:
            fabric_records = [
                _correspondence_record(symbol, c) for c in
                res.correspondences]
            self.journal.emit("semantic_investigation", {
                "symbol": symbol,
                "mode": ("decision" if (self.client is not None
                                        and self.client.ready)
                         else "b_mode"),
                "rounds": res.rounds_used,
                "decisions_ok": res.decisions_ok,
                "decisions_failed": res.decisions_failed,
                "strategies_tried": res.strategies_tried,
                "correspondences": [
                    {"repo_path": c.repo_path, "line": c.line,
                     "chosen_by": c.chosen_by} for c in
                    res.correspondences],
                "subject_path": subject_path,
                "registry_hit": cached,
                "fabric_records": fabric_records,
                "brief_rendered": brief_rendered,
            }, step_index=step, path=subject_path)
        except Exception:  # noqa: BLE001
            pass

    # --- the file-level seat (hand-built prompt sites) ------------------------
    def brief_for_file(self, path: str, seed_unit=None, *,
                       site: str = "file", step: int | None = None) -> str:
        """The investigator consult for HAND-BUILT prompt sites (the
        context-merge, the WF micro-prompt, ...): a file-level brief,
        memoized per path, seeded from any unit of the file the caller
        has in scope. Same laws as the unit seat — advisory, bounded,
        no oracle; the ATTACHMENT is budget-guarded at the site."""
        if path in self._file_briefs:
            return self._file_briefs[path]
        brief = ""
        if seed_unit is not None:
            brief = self.brief_for(seed_unit, step=step)
        if not brief:
            # the queue can seed a file-level investigation even with
            # no unit in scope (a synthetic unit for the path)
            queued = self._queued_seed(path)
            if queued:
                holder = _SyntheticSeedUnit(path)
                brief = self.brief_for(holder, step=step)
        self._file_briefs[path] = brief
        if self.journal is not None and brief:
            try:
                self.journal.emit("semantic_investigation", {
                    "site": site, "path": path, "file_level": True,
                    "brief_rendered": True},
                    step_index=step, path=path)
            except Exception:  # noqa: BLE001
                pass
        return brief

    # --- the retry hook (accumulated across units) --------------------------
    def revise(self, unit, failure_messages: list[str],
               *, step: int | None = None):
        """A failed attempt revises the SHARED graph — every unit's
        next brief reflects it (the accumulation law)."""
        unit_id = (getattr(unit, "unit_id", None)
                   or getattr(unit, "id", None) or None)
        state = self.unit_states.get(unit_id) if unit_id else None
        if state is None or state.strategy is None:
            return None
        from capybase.repair_strategy import render_brief, revise_strategy
        from capybase.revision import (
            Counterexample, claims_for_strategy, revise)
        implicated = claims_for_strategy(state.strategy, self.graph)
        if not implicated:
            return None
        cx = Counterexample(
            strategy_kind=state.strategy.kind,
            failure_signals=[m for m in failure_messages if m],
            attempt_no=len(self.unit_states),
            implicated_identities=implicated)
        revision = revise(self.graph, cx)
        # C2: retain the signals for the NEXT question's state
        _sig_path = getattr(unit, "path", "") or ""
        if _sig_path:
            kept = (self.recent_signals.get(_sig_path, [])
                    + [s for s in cx.failure_signals if s])[-3:]
            self.recent_signals[_sig_path] = kept
        # THE REGISTRY MUST NOT OUTLIVE A REFUTATION: the never-restart
        # law serves the registry's correspondence to later units as a
        # fresh SUPPORTED claim — a refuted correspondence re-entered
        # that way would UN-REFUTE itself in the shared graph. Drop
        # every registry entry whose subject re-enters successor search.
        for reentry in revision.successor_reentry:
            self.registry.pop(reentry.get("subject"), None)
        state.strategy = revise_strategy(state.strategy, revision,
                                         graph=self.graph)
        state.brief = render_brief(state.strategy)
        # EVERY unit's brief re-renders from the shared graph (their
        # states hold the same graph object; only strategy/brief stale)
        for other in self.unit_states.values():
            if other is state or other.strategy is None:
                continue
            try:
                other.strategy = revise_strategy(
                    other.strategy, revision, graph=self.graph)
                other.brief = render_brief(other.strategy)
            except Exception:  # noqa: BLE001 - never fatal
                continue
        if self.journal is not None:
            try:
                self.journal.emit("semantic_investigation_revised", {
                    "refuted": revision.refuted_any,
                    "changes": len(revision.changes),
                    "successor_reentry": len(revision.successor_reentry),
                    "kind_after": state.strategy.kind,
                    "fabric_records": [
                        _counterexample_record(cx, revision)],
                }, step_index=step, path=getattr(unit, "path", None))
            except Exception:  # noqa: BLE001
                pass
        return revision


def _correspondence_record(symbol: str, c: Correspondence) -> dict:
    """A fabric-shaped EvidenceRecord for a chosen correspondence
    (DIRECT_OBSERVATION: a repo scan found the site; the DECISION
    chose among scanned candidates)."""
    from capybase.evidence_fabric import (
        CLASS_DIRECT_OBSERVATION, EvidenceRecord, EntityRef,
        POLARITY_SUPPORT)
    return EvidenceRecord(
        id=f"m15-corr-{symbol}-{c.repo_path}-{c.line}",
        producer="m15-investigator",
        subjects=(EntityRef("symbol", symbol),),
        assertion=(f"evolved correspondence chosen at "
                   f"{c.repo_path}:{c.line} ({c.chosen_by})"),
        polarity=POLARITY_SUPPORT,
        evidence_class=CLASS_DIRECT_OBSERVATION,
        independence_group=f"scan:{c.strategy or 'initial'}",
        raw_details={"repo_path": c.repo_path, "line": c.line,
                     "line_text": c.line_text[:200],
                     "chosen_by": c.chosen_by},
    ).to_dict()


def _counterexample_record(cx, revision) -> dict:
    from capybase.evidence_fabric import (
        CLASS_DIRECT_OBSERVATION, EvidenceRecord, EntityRef,
        POLARITY_CONTRADICT)
    return EvidenceRecord(
        id=f"m15-counterexample-{cx.strategy_kind}-{cx.attempt_no}",
        producer="m15-investigator",
        subjects=(EntityRef("diagnostic", cx.strategy_kind),),
        assertion=(f"failed repair ({cx.strategy_kind}) contradicted "
                   f"{len(revision.changes)} claim(s)"),
        polarity=POLARITY_CONTRADICT,
        evidence_class=CLASS_DIRECT_OBSERVATION,
        independence_group=f"attempt:{cx.attempt_no}",
        raw_details={"signals": cx.failure_signals[:5]},
    ).to_dict()


def _attach_brief_advisory(prompt: str, brief: str,
                           token_budget: int) -> str:
    """Attach an investigation brief to a HAND-BUILT prompt as an
    advisory block — the merge site's counterpart of the context
    builder's investigation_brief section.

    THE BUDGET GUARD (the law for hand-built sites): the brief may
    never displace the task or blow the context window — if appending
    it would exceed the site's token budget (chars/4 heuristic, the
    same arithmetic the merge ladder uses), the prompt returns
    UNCHANGED. Advisory means droppable, by construction.
    """
    if not brief:
        return prompt
    block = ("\n\nSEMANTIC INVESTIGATION BRIEF (advisory evidence from a "
             "repository scan; proposals, not instructions):\n" + brief)
    if (len(prompt) + len(block)) // 4 > token_budget:
        return prompt
    return prompt + block


def _unit_evidence_lines(unit, symbol: str = "") -> list[str]:
    """The unit's own evidence for the question STATE (S30-226: the
    decision model had NOTHING — now it sees the file, the language,
    and the three sides' heads, verbatim, bounded to the cap)."""
    lines = []
    path = getattr(unit, "path", None)
    if path:
        lines.append(f"conflict file: {path}")
    lang = getattr(unit, "language", None)
    if lang:
        lines.append(f"language: {lang}")
    bare = (symbol.split("::")[-1] if symbol else "")
    for side_name in ("base", "current", "replayed"):
        side = getattr(unit, side_name, None)
        text = (getattr(side, "text", "") or "").strip()
        if not text:
            continue
        all_lines = text.split("\n")
        # C3: when the symbol occurs BEYOND the head, send the ±2
        # window around its first occurrence instead — the head may
        # not contain the discriminating fragment on large conflicts.
        window = None
        if bare:
            for i, ln in enumerate(all_lines):
                if bare in ln:
                    if i >= 3:
                        lo, hi = max(0, i - 2), min(len(all_lines), i + 3)
                        window = "\n".join(all_lines[lo:hi])
                    break
        shown = window or "\n".join(all_lines[:3])
        tag = "window" if window else "head"
        lines.append(f"{side_name.upper()} side ({tag}):\n{shown}")
    return lines[:12]


class _SyntheticSeedUnit:
    """A minimal unit stand-in for queue-seeded file investigations
    (path only; the seed comes from the queue, the evidence from the
    offer's note lines)."""

    def __init__(self, path: str, note: str = "") -> None:
        self.path = path
        self.unit_id = f"seed:{path}"
        self.language = None
        self.enclosing_symbol = ""
        self.structural_metadata = {}
        self.replayed = _NS(text=note)
        self.current = _NS(text="")
        self.base = _NS(text="")


class _NS:
    def __init__(self, text): self.text = text


def symbol_from_lines(lines) -> str:
    """The first definition-shaped symbol in a region's lines (the
    F1b extractor for residual/arity text). Uses the FIXED def regex
    (whitespace-bounded return-type chunk)."""
    for raw in lines or ():
        s = (raw or "").strip()
        if not s or s.endswith(";"):
            continue
        m = _SEED_DEF_RX.match(s)
        if m and m.group(1) and len(m.group(1)) > 2:
            return m.group(1).split("::")[-1]
    return ""


def _site_marker(repo_path: str) -> str:
    """C4: the candidate's file class — a header candidate matching
    the replayed signature is stronger evidence; the model could not
    see file class before."""
    p = (repo_path or "").lower()
    if p.endswith((".h", ".hpp", ".hh")):
        return "[header]"
    if p.endswith((".cpp", ".cc", ".cxx", ".c")):
        return "[impl]"
    if p.endswith(".rs"):
        return "[rust-source]"
    return "[source]"
