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

M15-8 LANDED HERE: ``CentralInvestigator`` (one investigator per
case, the accumulated state) lives in this module — the old
"single-purpose loop, the center lands elsewhere" posture is
history.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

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
    _symbol_group_anchor,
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
    #: S30-235's IDENTITY outcome: (repo_path, line) of the symbol's
    #: unchanged definition — set when the gate closes the question
    #: deterministically (zero asks, no MOVED_TO claim, no registry)
    identity_site: tuple[str, int] | None = None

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
        # S30-237: non-vendored candidates first (stable within each
        # group — deterministic scan order preserved); a vendored hit
        # is offered only when the cap leaves it room
        candidates = sorted(candidates,
                            key=lambda c: _is_vendored(c.repo_path))
        keys = [f"{c.repo_path}:{c.line}" for c in candidates]
        descriptions = {
            f"{c.repo_path}:{c.line}": (
                f"{_site_marker(c.repo_path)} {c.repo_path}:{c.line}: "
                f"{c.line_text[:150]}")
            for c in candidates}
        # S30-236: NONE and uncertainty are DIFFERENT answers with
        # different consequences — "demonstrably not the successor"
        # (a grounded rejection; the candidate never returns) versus
        # "the evidence cannot decide" (no rejection; acquisition)
        descriptions[VERDICT_INSUFFICIENT_EVIDENCE] = (
            "the provided evidence cannot decide which candidate is "
            "the evolved form")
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
                  f"choose the none option only when a candidate is "
                  f"demonstrably not the evolved form, or the "
                  f"insufficient option when the evidence cannot "
                  f"decide."),
            options=keys + [VERDICT_INSUFFICIENT_EVIDENCE],
            criteria_descriptions=descriptions,
            context=context,
            allow_none=True, kind="choice", version=QUESTION_VERSION,
        )

    #: S30-237: THE RETRIEVAL-ACTION VOCABULARY — the strategy
    #: question's options are EXECUTABLE ACTIONS, one kind only (the
    #: critique: the old list mixed evolution hypotheses with
    #: retrieval actions and a filter criterion — a small decision
    #: model cannot compare mixed kinds). Display key <-> the expander
    #: strategy it runs; hypothesis-style options live ONLY in the
    #: claim layer.
    ACTION_FOR_STRATEGY = {
        "moved_to_object": "SCAN_TREE_DEFINITIONS",
        "signature_compatible": "SCAN_NEAR_NAMES",
        "wrapper": "SCAN_CALLS_IN_BODIES",
        "original_callers": "LIST_OLD_CALL_SITES",
        "receiver_ownership": "SCAN_RECEIVER_DECLARATIONS",
        "distributed": "SCAN_SAME_DATA_METHODS",
        "removed": "VERIFY_ABSENCE",
        "member_declaration": "SCAN_MEMBER_DECLARATIONS",
    }
    STRATEGY_FOR_ACTION = {v: k for k, v in ACTION_FOR_STRATEGY.items()}
    ACTION_DESCRIPTIONS = {
        "SCAN_TREE_DEFINITIONS": (
            "retrieve every definition of the symbol anywhere in the "
            "tree, under any owner"),
        "SCAN_NEAR_NAMES": (
            "retrieve near-name definitions (edit distance <= 2) — "
            "the rename-with-drift shape"),
        "SCAN_CALLS_IN_BODIES": (
            "retrieve calls of the symbol inside other bodies — the "
            "adapter/wrapper shape"),
        "LIST_OLD_CALL_SITES": (
            "list the old form's remaining call sites — the migration "
            "to-do list"),
        "SCAN_RECEIVER_DECLARATIONS": (
            "retrieve the declaration lines of the variables calling "
            "the symbol"),
        "SCAN_SAME_DATA_METHODS": (
            "retrieve methods operating on the same receiver data"),
        "VERIFY_ABSENCE": (
            "verify whether any occurrence of the symbol remains "
            "anywhere"),
        "SCAN_MEMBER_DECLARATIONS": (
            "retrieve the member's DECLARATION — struct/class fields "
            "and Rust struct members — never its uses"),
        STOP_INVESTIGATING: (
            "no retrieval can help — stop and report honestly"),
        VERDICT_INSUFFICIENT_EVIDENCE: (
            "the evidence cannot decide which retrieval would help"),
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
        remaining = [self.ACTION_FOR_STRATEGY[s]
                     for s in EXPANSION_STRATEGIES if s not in tried]
        options = (remaining + [STOP_INVESTIGATING]
                   + [VERDICT_INSUFFICIENT_EVIDENCE])
        context = ([self.PURPOSE_FRAMING]
                   + list(context_lines or [])[:11])
        if rejected:
            keep = [r for r in rejected if r][-6:]
            context.append(
                f"already rejected as the evolved form "
                f"({len(rejected)} site(s)): {', '.join(keep)}")
        tried_names = [self.ACTION_FOR_STRATEGY.get(t, t)
                       for t in tried]
        context.append(
            f"retrievals already run: {', '.join(tried_names) or 'none'}")
        return DecisionQuestion(
            text=(f"No candidate matched {symbol!r}. Which retrieval "
                  f"action would best help establish what happened to "
                  f"it? Each action runs deterministically and its "
                  f"findings become the next evidence."),
            options=options,
            criteria_descriptions={
                a: self.ACTION_DESCRIPTIONS.get(a, a) for a in options},
            context=context,
            allow_none=False, kind="choice", version=QUESTION_VERSION,
        )

    def _acquisition_question(self, seed, tried_actions: list[str],
                              context_lines: list[str] | None = None,
                              ) -> DecisionQuestion:
        """S30-237: the EXPRESSION-ANCHORED first question — not
        "which candidate is the evolved form" (there is no definition
        seed to evolve) but "which retrieval would best help establish
        what happened", options exclusively the role's executable
        actions. The chosen action runs deterministically; only with
        its findings in hand does a relationship question fire."""
        actions = [a for a in ROLE_ACTIONS.get(
            seed.syntactic_role, ()) if a not in tried_actions]
        options = actions + [STOP_INVESTIGATING,
                             VERDICT_INSUFFICIENT_EVIDENCE]
        context = ([self.PURPOSE_FRAMING]
                   + list(context_lines or [])[:11])
        context.append(
            f"retrievals already run: "
            f"{', '.join(tried_actions) or 'none'}")
        role_phrase = _ROLE_PHRASES.get(seed.syntactic_role, "an use")
        recv = (seed.receiver or "").strip()
        _of = f" (a member of {recv!r})" if recv else ""
        return DecisionQuestion(
            text=(f"The replayed change uses {seed.spelling!r}{_of} as "
                  f"{role_phrase} and the region does not apply "
                  f"cleanly. Which retrieval action would best help "
                  f"establish what happened to it in the current "
                  f"tree? The action runs deterministically and its "
                  f"findings become the evidence."),
            options=options,
            criteria_descriptions={
                a: self.ACTION_DESCRIPTIONS.get(a, a) for a in options},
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
                    base_text: str = "",
                    ) -> InvestigationResult:
        res = InvestigationResult()
        candidates = list(initial)
        seen: set[tuple[str, int]] = {(c.repo_path, c.line or 1)
                                 for c in initial}
        tried: list[str] = []
        rejected: list[str] = []
        context = list(context_lines or [])

        # 0) S30-235's IDENTITY GATE (deterministic, BEFORE any ask —
        #    identifying a definition never establishes a move): when
        #    the symbol's own side already carries the candidates'
        #    signatures (the base side is the FULL FILE for real
        #    units), there is NO evolution question to ask. Compose
        #    the identity result: zero SystemOne asks, no MOVED_TO
        #    claim, no registry entry — the honest brief is that the
        #    symbol is unchanged and the conflict is elsewhere.
        if initial and base_text:
            site = _identity_site(symbol, initial, base_text)
            if site is not None:
                res.identity_site = site
                res.rounds_used = 0
                res.notes.append(
                    f"identity: {symbol!r} is unchanged (defined at "
                    f"{site[0]}:{site[1]}) — no evolution question")
                return res

        for round_no in range(1, max_rounds + 1):
            res.rounds_used = round_no

            # 1) screen (decision-guided); fail-open -> B-mode surfaces
            # all. With NO candidates there is nothing to screen — skip
            # straight to strategy selection (asking an empty-options
            # question is a protocol error that would masquerade as a
            # decision failure and wrongly abandon guidance).
            if self._decide and candidates:
                # RR-F-12: the SAME order the screen displays (vendored
                # last) — the old unsorted list's rejected keys could
                # diverge from the displayed ones, and the NONE branch
                # rejected ALL N candidates including the tail the screen
                # NEVER displayed (the question literally instructs
                # 'answer NONE if the evolved form is not among them').
                candidates = sorted(
                    candidates, key=lambda c: _is_vendored(c.repo_path))
                out = self._ask(self._screen_question(symbol, candidates,
                                                      context))
                if out.ok and out.answer is not None:
                    res.decisions_ok += 1
                    shown = candidates[:self.SCREEN_OPTION_CAP]
                    unshown = candidates[self.SCREEN_OPTION_CAP:]
                    texts = [f"{c.repo_path}:{c.line}" for c in shown]
                    if out.answer.choice == NONE_OF_THE_ABOVE:
                        res.notes.append(
                            f"round {round_no}: NONE_MATCH (not termination)")
                        rejected.extend(texts)
                        if unshown:
                            # RR-F-12: the unshown tail is NOT rejected —
                            # the screen never offered it. Screen the next
                            # slice before any expansion strategy spends
                            # an ask on new candidates.
                            candidates = unshown
                            continue
                    elif (out.answer.choice
                          == VERDICT_INSUFFICIENT_EVIDENCE):
                        # cannot decide is NOT a rejection — the
                        # candidates stay live; acquisition continues
                        res.notes.append(
                            f"round {round_no}: evidence cannot decide "
                            "(no candidate rejected)")
                    else:
                        if out.answer.choice in texts:
                            chosen = shown[
                                texts.index(out.answer.choice)]
                            chosen.chosen_by = DECISION
                            chosen.round_no = round_no
                            # C5: ONE claim-confirmation ask before the
                            # choice composes — the verdict GATES it
                            # (decisions are evidence, never authority:
                            # SUPPORTED composes as today; CONTRADICTED
                            # composes INSUFFICIENT and blocks the
                            # registry; INSUFFICIENT composes doubt).
                            # S30-236: STAGE 2 ONLY WITH NEW EVIDENCE
                            # — a second vote is not corroboration.
                            # The M15-4 probes run deterministically
                            # between the pick and the confirmation;
                            # their findings ARE the confirmation's
                            # new evidence, and with none the second
                            # ask is skipped (the claim stands on the
                            # screen's evidence alone).
                            probe_lines = self._probe_evidence(
                                symbol, chosen)
                            verdict = (self._confirm_choice(
                                subject_path, symbol, chosen, context,
                                extra_evidence=probe_lines)
                                if probe_lines else None)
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
                if choice == VERDICT_INSUFFICIENT_EVIDENCE:
                    # cannot decide which retrieval — the deterministic
                    # order is the honest fallback, no strategy rejected
                    res.notes.append(
                        f"round {round_no}: evidence cannot decide the "
                        "retrieval (deterministic order continues)")
                else:
                    strategy = self.STRATEGY_FOR_ACTION.get(choice)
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
                   if (h.anchor.repo_path, h.anchor.line or 1)
                   not in seen]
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
                   if (h.anchor.repo_path, h.anchor.line or 1)
                   not in seen]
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

    def _probe_evidence(self, symbol: str,
                        chosen: Correspondence) -> list[str]:
        """The deterministic pre-confirmation probes (S30-236 — the
        M15-4 observation layer's first production caller): migrated
        callers of the evolved form, and the old-form sites still
        remaining. Findings render as evidence lines; an empty list
        means NO new evidence and the confirmation is skipped."""
        out: list[str] = []
        try:
            from capybase.observation import (
                OBS_COUNT_OLD_SITES_REMAINING,
                OBS_FIND_MIGRATED_CALLERS, Observer)
            obs = Observer(self.expander)
            evolved = chosen.evolved_symbol or symbol
            # RR53-12: for a SAME-NAME move (evolved == symbol) the
            # migrated-callers probe runs the IDENTICAL expand as
            # count_old_sites_remaining under the opposite label — its
            # hits rendered as migrated-caller "new evidence" gating
            # the stage-2 ask while being pre-existing callers
            # (probed: both probes render the same hits). Skip it; the
            # remaining-sites probe below reports the same sites under
            # the honest label.
            if evolved != symbol:
                r1 = obs.observe(OBS_FIND_MIGRATED_CALLERS, symbol=symbol,
                                 evolved_symbol=evolved,
                                 evolved_path=chosen.repo_path,
                                 evolved_line=chosen.line)
                for hit in (r1.found or [])[:3]:
                    loc = hit.get("repo_path") or hit.get("path") or ""
                    ln = hit.get("line") or ""
                    text = (hit.get("line_text") or "")[:110]
                    out.append(f"probe find_migrated_callers: {loc}:{ln}: "
                               f"{text}")
            r2 = obs.observe(OBS_COUNT_OLD_SITES_REMAINING, symbol=symbol)
            site = (chosen.repo_path, chosen.line)
            others = [h for h in (r2.found or [])
                      if (h.get("repo_path"), h.get("line")) != site]
            # the chosen definition itself is not NEW evidence — the
            # screen already showed it; only OTHER old-form sites are
            if others:
                out.append(f"probe count_old_sites_remaining: "
                           f"{len(others)} other old-form site(s) "
                           "remain")
        except Exception:  # noqa: BLE001 - probes are best-effort
            return out
        return out

    def _confirm_choice(self, subject_path: str, symbol: str,
                        chosen: Correspondence,
                        context_lines: list[str],
                        extra_evidence: list[str] | None = None,
                        ) -> str | None:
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
            evidence = (region[:6] + list(extra_evidence or [])
                        + [c for c in (context_lines or [])
                           if "SOURCE AFTER" in c
                           or "REPLAYED" in c][:2])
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
            out = self._ask(q)   # RR-F-24: the asking path's belt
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
        # RR53-09: anchor each call line's count to the SYMBOL's own
        # group — the enclosing predicate head was counted before
        old_arities = sorted({
            _param_count(h.line_text, _symbol_group_anchor(h.line_text, symbol))
            for h in calls.hits
            if _param_count(h.line_text,
                            _symbol_group_anchor(h.line_text, symbol))
            is not None})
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

# --- S30-234: THE TYPED SEED — syntactic roles, not "anything vaguely
# --- declaration-shaped" -------------------------------------------------------
#
# The trial exhibits caught the class: a `for (` loop line became the
# symbol `for` (a keyword, never an entity), a constructor declaration
# was invisible (its `;` terminator), and member chains / qualified
# references — the shapes the era-drift conflicts are actually ABOUT —
# had no seed path at all. A seed now carries a ROLE, and the role
# decides what investigation (if any) the shape can support.

#: Language-keyword stoplist (the conservative C/C++/Rust/Python
#: union): a keyword is never an entity seed. `assert` rides along —
#: an `assert(...)` line seeds nothing either.
KEYWORD_STOPLIST = frozenset({
    "for", "if", "else", "while", "switch", "case", "default", "do",
    "return", "goto", "break", "continue", "throw", "catch", "try",
    "except", "finally", "new", "delete", "sizeof", "typeof",
    "instanceof", "def", "fn", "class", "struct", "enum", "union",
    "interface", "namespace", "using", "typedef", "template",
    "operator", "implicit", "explicit", "pub", "unsafe", "match",
    "loop", "await", "async", "yield", "with", "lambda", "assert",
    "static_assert", "constexpr", "noexcept", "override", "virtual",
    "static", "const", "let", "var", "val", "mut", "impl", "trait",
    "where", "as", "in", "is", "not", "and", "or", "self", "this",
})

#: The syntactic roles a seed can carry. The STRONG roles (definition,
#: qualified_reference, constructor_init) assert a specific
#: relationship shape; member_access and call are WEAK — usable, but
#: the T3 gates decide whether they earn questions.
ROLE_DEFINITION = "definition"
ROLE_QUALIFIED_REFERENCE = "qualified_reference"
ROLE_CONSTRUCTOR_INIT = "constructor_init"
ROLE_MEMBER_ACCESS = "member_access"
ROLE_CALL = "call"


@dataclass
class SymbolSeed:
    """One typed investigation seed (S30-234): a spelling PLUS the
    syntactic role that decides what the seed can support. A seed
    without a meaningful role declines; a role without an unresolved
    anchor declines at the T3 gates."""
    spelling: str
    syntactic_role: str
    #: where the seed was extracted from (unit side / signature /
    #: residual note); the enum is informal but pinned by tests
    source: str = "unit_replayed"
    #: the unit path / file the region belongs to
    source_region: str = ""
    #: the enclosing scope when known (structural layer)
    enclosing_scope: str = ""
    #: the residual reason / failure signal that ties this seed to an
    #: unresolved problem, when the seed came from one
    related_unresolved: str = ""
    #: for qualified references: the MEMBER being referenced
    #: (MatchMode::BUILD_PARSE_RESULT -> BUILD_PARSE_RESULT); for
    #: path-root chains (crate::a::b) the FULL PATH, context-only
    member: str = ""
    #: for member accesses: the RECEIVER chain minus the final segment
    #: (transformer.options.heap_based_parser -> "transformer.options")
    receiver: str = ""
    #: S31-3: the receiver's declared TYPE, resolved deterministically
    #: from the file's own declaration lines (a parameter or local
    #: declaration of the receiver's base identifier). Empty when the
    #: declaration is not textual in the file (auto/lambda captures) —
    #: the question then falls back to the S30-245 receiver phrasing.
    receiver_type: str = ""


# the classifier's building blocks (conservative lexical — no parser;
# layered on the boundary-safe return-type chunk)
_RX_QUALIFIED = re.compile(r"\b([A-Za-z_]\w*(?:<[^>]*>)?)::([A-Za-z_]\w*)")
#: S30-245: Rust path SYNTAX roots — `crate::`, `self::`, `super::` are
#: not entities (the shakedown asked "whether 'crate' still declares
#: this member" — nonsense); a root-qualified chain seeds its LAST
#: segment (the item). `std::` is a crate NAME, not syntax — untouched.
PATH_ROOTS = frozenset({"crate", "self", "super"})
#: S31-2 (S30-245's registered exclusion, closed): chain heads that are
#: NEVER the searchable entity — `std` is the C++ standard namespace AND
#: a Rust prelude crate; `core`/`alloc` the same class. The 45-case run
#: spent four protobuf-0006 asks on 'std' (not an entity); such chains
#: seed the ITEM, exactly like a path-root chain.
CRATE_NAME_ROOTS = frozenset({"std", "core", "alloc"})
#: the WHOLE chain in one match (`crate::vec::AlignedVec`)
_RX_PATH_CHAIN = re.compile(
    r"\b[A-Za-z_]\w*(?:::[A-Za-z_]\w*(?:<[^>]*>)?)+")
#: member chains — EVERY .name / ->name segment (a plain findall of
#: `word.name` loses the chain's tail to non-overlapping matches:
#: `transformer.options.heap_based_parser` would yield only `options`)
_RX_MEMBER = re.compile(r"(?:\.|->)([A-Za-z_]\w*)")
_RX_DECL = re.compile(  # `Type name(args);` — the constructor-init shape
    rf"^(?:{_RET_TYPE_CHUNK})(?:[\w:<>,\s]*::)?"
    r"([A-Za-z_]\w*)\s*\(([^)]*)\)\s*;")
_RX_KEYWORD_DEF = re.compile(  # `def name(` / `fn name(` / `class Name(`
    r"^(?:def|fn|class|struct|enum|union|interface|trait|impl)\s+"
    r"([A-Za-z_]\w*)")
#: a leading word that makes the rest of the line an EXPRESSION, not a
#: declaration (`return foo(x);` is a call under return)
_RX_EXPR_LEAD = re.compile(
    r"^(?:return|throw|await|yield|case|goto|else)\b")


def classify_line(line: str) -> SymbolSeed | None:
    """One line -> one typed seed (or None). Conservative lexical
    classification; the FIRST matching shape wins in this order:

    1. keyword-prefixed definition (`class EmptySlot(`, `def name(`)
    2. definition-shaped with a body (`void Owner::name(...) {` and
       the bare `name(...) {` forms) — the definition shape wins over
       the qualified-reference reading of the same line
    3. qualified reference (`MatchMode::BUILD_PARSE_RESULT`) — the
       QUALIFIER is the entity
    4. constructor declaration (`Type name(args);`) — the TYPE is the
       entity
    5. member access (`transformer.options.heap_based_parser`) — the
       final member is the entity; assignment LHS members do not seed
    6. bare call (`foo(x);` / `foo(x)`) — weak, last resort

    A candidate spelling in the keyword stoplist is a rejection (a
    loop is not an entity); an ` = `-assignment's left-hand member
    access is skipped (writing a member is not an unresolved use).
    """
    s = (line or "").strip()
    if not s:
        return None

    def ok(name: str, role: str, *, head: bool = True) -> SymbolSeed | None:
        # the stoplist governs EXPRESSION-HEAD names only — `for (` is
        # control flow, but `.match(` / `.union(` are real members
        # (S30-239: the uniform application rejected re.match and
        # obj.match outright)
        if not name or len(name) <= 2:
            return None
        if head and name in KEYWORD_STOPLIST:
            return None
        return SymbolSeed(spelling=name, syntactic_role=role)

    # 1) keyword-prefixed definitions
    m = _RX_KEYWORD_DEF.match(s)
    if m:
        return ok(m.group(1), ROLE_DEFINITION)
    # 2) the definition shape (multi-word returns, qualifiers, and the
    #    boundary-safe chunk all live in _SEED_DEF_RX); a trailing `;`
    #    is shape 4's and a trailing `,` is a call/data-list entry
    #    (shape 6) — a multi-line def HEAD cut mid-params lands there
    #    too, as the weak role, honestly
    if (not s.endswith(";") and not s.endswith(",")
            and not _RX_EXPR_LEAD.match(s)):
        m = _SEED_DEF_RX.match(s)
        if m:
            seed = ok(m.group(1).split("::")[-1], ROLE_DEFINITION)
            if seed:
                return seed
    # 3) qualified references — the qualifier is the searchable entity;
    #    a PATH-ROOT-qualified chain (crate::/self::/super::) seeds its
    #    LAST segment (the item) with the full path riding as context
    m = _RX_PATH_CHAIN.search(s)
    if m:
        chain = m.group(0)
        # generics first: angle content may itself carry `::`
        # (`std::map<std::string, int>` would otherwise split inside the
        # brackets and seed `string, int>` — the item is the last segment
        # BEFORE any generics)
        path = chain.split("<", 1)[0].rstrip(":")
        segs = [seg for seg in path.split("::") if seg]
        # S31-2: a path-root OR crate-name head seeds the item, and ANY
        # chain of >= 3 segments is a PATH (X::Y::Z — the head is a
        # namespace/crate/module route, not a local type whose members
        # move), so it seeds the item too. Two-segment local qualifiers
        # (`MatchMode::BUILD_PARSE_RESULT`) keep the qualifier-entity
        # reading: a local type's members moving IS the question there.
        if (len(segs) >= 2
                and (segs[0] in PATH_ROOTS
                     or segs[0] in CRATE_NAME_ROOTS
                     or len(segs) >= 3)):
            item = segs[-1]
            if len(item) > 2:
                seed = ok(item, ROLE_QUALIFIED_REFERENCE, head=False)
                if seed:
                    seed.member = chain        # full path: context only
                    return seed
    m = _RX_QUALIFIED.search(s)
    if m:
        seed = ok(m.group(1), ROLE_QUALIFIED_REFERENCE, head=False)
        if seed:
            seed.member = m.group(2)
            return seed
    # 4) constructor declarations: return-type + name + params + `;`
    m = _RX_DECL.match(s)
    if m:
        m2 = _SEED_DEF_RX.match(s)
        if m2:
            # the TYPE is the chunk the def-regex consumed as its
            # return-type prefix — re-extract it as the entity
            typ = _RET_TYPE_PREFIX(s)
            if typ:
                seed = ok(typ, ROLE_CONSTRUCTOR_INIT)
                if seed:
                    return seed
    # 5) member access — the final segment of the chain; skip the
    #    assignment-LHS shape (`params.can_be_null = ...` writes)
    m = _RX_MEMBER.findall(s)
    if m:
        # RR17-14: a REAL assignment '=' — the bare s.find("=") hit
        # the '=' inside ==/!=/<=/>= and read every member BEFORE a
        # comparison as an LHS write (if obj.flag == True: dropped the
        # flag seed entirely; probe pre-fix: all four comparison
        # shapes returned None). The lookarounds exclude the compound
        # operators and keep the plain write shape.
        # RR40-02: the lookahead must also refuse '>' — the '=' of a
        # fat arrow (Rust match arms/closures, JS/TS arrow functions)
        # matched as an assignment, and every member access left of
        # '=>' was dropped as an LHS write.
        m_assign = re.search(r"(?<![!<>=])=(?![=>])", s)
        eq = m_assign.start() if m_assign else -1
        for name in reversed(m):
            if eq >= 0:
                # RR21-36: the old index-0 s.find(name) shadowed the
                # RHS read two ways — a substring inside an LHS
                # identifier (total_count shadowed stats.count's
                # 'count') and a same-name LHS write target
                # (cfg.enabled = sanitize(cfg.enabled) found the LHS
                # hit first and dropped BOTH). A member READ is an
                # occurrence strictly AFTER the '=' (a .name / ->name
                # on the RHS); only a name with no RHS occurrence is
                # the written member.
                rhs_m = re.search(
                    rf"(?:\.|->)\s*{re.escape(name)}\b", s[eq + 1:])
                if not rhs_m:
                    continue  # the member being WRITTEN, not read
            seed = ok(name, ROLE_MEMBER_ACCESS, head=False)
            if seed:
                # S30-245: name the receiver — the identifier CHAIN
                # immediately before the final separator
                # (transformer.options.heap_based_parser ->
                # "transformer.options"), never the surrounding text
                # RR23-06: anchor to the actual ACCESS OPERATOR
                # preceding the name — rfind(name) matched the LAST
                # raw substring (the prefix of default_timeout_ms, a
                # comment mention, a later argument), and s[:cut] then
                # ended mid-word: the receiver chain regex found
                # nothing and the receiver silently died to "".
                _m_acc = list(re.finditer(
                    rf"([A-Za-z_]\w*(?:\s*(?:\.|->)\s*[A-Za-z_]\w*)*)"
                    rf"\s*(?:\.|->)\s*{re.escape(name)}\b", s))
                if _m_acc:
                    _recv = _m_acc[-1].group(1).strip()
                    seed.receiver = (_recv
                                     if _recv and len(_recv) < 60 else "")
                else:
                    seed.receiver = ""
                return seed
    # 6) a bare call (weak): def-shaped even with the `;` — `foo(a);`
    if not _RX_EXPR_LEAD.match(s):
        m = re.match(rf"^(?:[\w:<>,\s]*::)?([A-Za-z_]\w*)\s*\(", s)
        if m:
            return ok(m.group(1).split("::")[-1], ROLE_CALL)
    return None


def _RET_TYPE_PREFIX(line: str) -> str:
    """The return-type chunk a def-shape match consumed (the tokens
    before the final whitespace ahead of the name) — used to recover
    the TYPE of a constructor declaration."""
    m = re.match(rf"({_RET_TYPE_CHUNK})", (line or "").strip())
    if not m:
        return ""
    return m.group(1).strip().rstrip("*& \t")


def _norm_code_line(line: str) -> str:
    """Whitespace-collapsed line form (the identity comparison's
    normalizer — indentation and spacing drift must not masquerade
    as evolution)."""
    return " ".join((line or "").split())


def _identity_site(symbol: str, candidates, base_text: str):
    """S30-235's identity check: EVERY candidate's definition line is
    already present (normalized) in the unit's base side — the FULL
    FILE for real units — and the symbol occurs there. Returns the
    first candidate's site; None whenever any candidate is NEW (a new
    signature means evolution is possible and the question is real)."""
    base_lines = {_norm_code_line(l)
                  for l in (base_text or "").splitlines() if l.strip()}
    bare = symbol.split("::")[-1]
    if not any(bare in l for l in base_lines):
        return None
    hit = None
    for c in candidates:
        norm = _norm_code_line(getattr(c, "line_text", "") or "")
        if not norm or norm not in base_lines:
            return None
        if hit is None:
            hit = (c.repo_path, c.line)
    return hit


#: S30-237: the roles whose investigation STARTS from the unresolved
#: EXPRESSION, not from a definition seed — the critique's finding:
#: "the current no_seed result means Capybase cannot begin an
#: investigation unless it finds the kind of symbol its extractor
#: already knows how to search for"
_ANCHORED_ROLES = frozenset({
    ROLE_MEMBER_ACCESS, ROLE_QUALIFIED_REFERENCE})

#: each anchored role's retrieval actions, in deterministic order
ROLE_ACTIONS: dict[str, tuple[str, ...]] = {
    ROLE_MEMBER_ACCESS: (
        "SCAN_MEMBER_DECLARATIONS", "SCAN_TREE_DEFINITIONS",
        "SCAN_CALLS_IN_BODIES", "SCAN_SAME_DATA_METHODS",
        "SCAN_RECEIVER_DECLARATIONS", "VERIFY_ABSENCE"),
    ROLE_QUALIFIED_REFERENCE: ("SCAN_TREE_DEFINITIONS", "VERIFY_ABSENCE"),
}

#: the plain-language phrase for a role (the acquisition question's
#: subject line)
_ROLE_PHRASES = {
    ROLE_MEMBER_ACCESS: "a member access",
    ROLE_QUALIFIED_REFERENCE: "a qualified reference",
    ROLE_CONSTRUCTOR_INIT: "a constructor initialization",
    ROLE_CALL: "a call",
    ROLE_DEFINITION: "a definition",
}


def uncertainty_phrase(seed, symbol: str) -> str:
    """The role-specific statement of WHAT is uncertain (the
    actionability gate's second question — never 'find the evolved
    form of an arbitrary token')."""
    role = seed.syntactic_role if seed is not None else ""
    if role == ROLE_QUALIFIED_REFERENCE:
        return (f"uncertainty: whether {symbol!r} still declares this "
                "member with this shape in the current tree")
    if role == ROLE_CONSTRUCTOR_INIT:
        return (f"uncertainty: whether the type {symbol!r} still exists "
                "with this constructor shape in the current tree")
    if role == ROLE_MEMBER_ACCESS:
        recv = (getattr(seed, "receiver", "") or "").strip()
        rtype = (getattr(seed, "receiver_type", "") or "").strip()
        if recv and rtype:
            _whose = f"on its receiver {recv!r} (type {rtype!r})"
        elif recv:
            _whose = f"on its receiver {recv!r}"
        else:
            _whose = "on its receiver"
        return (f"uncertainty: whether the member {symbol!r} still exists "
                f"{_whose} in the current tree")
    return (f"uncertainty: where the evolved definition of {symbol!r} "
            "lives (its owner or signature may have changed)")


def resolve_receiver_type(seed, unit) -> str:
    """S31-3: the receiver's declared TYPE, resolved deterministically
    from the file's own text — zero model calls, evidence-only.

    The receiver's BASE identifier (the first segment of its chain;
    only simple identifiers resolve — `transformer.options` members
    would need type propagation, not a declaration) is looked up in
    the unit's file (original_worktree_text, then the sides) as:

    - a C-family parameter (``const ScanInput &input,`` / ``Type input)``),
    - a C-family local (``ScanInput input = ...`` / ``Type input;``),
    - a python annotation (``input: ScanInput``).

    ``auto``/``var`` declarations are textual dead ends (the type is
    not in the file) and return empty — the question then keeps the
    S30-245 receiver phrasing. Same for anything unresolvable: an
    absent type is stated by its absence, never guessed.
    """
    recv = (getattr(seed, "receiver", "") or "").strip()
    if not recv or not re.fullmatch(r"[A-Za-z_]\w*", recv):
        return ""  # a chain (x.y) or empty — only simple identifiers
    base = re.escape(recv)
    texts = []
    for src in (getattr(unit, "original_worktree_text", None),
                getattr(getattr(unit, "replayed", None), "text", None),
                getattr(getattr(unit, "current", None), "text", None)):
        t = (src or "").strip()
        if t and t not in texts:
            texts.append(t)
    # python annotation: `input: ScanInput`
    for t in texts:
        m = re.search(rf"\b{base}\s*:\s*([A-Za-z_][\w.]*)", t)
        if m and m.group(1) not in ("self", "cls"):
            return m.group(1)
    # C-family: a parameter or local (const Type &name, / Type name) —
    # a SINGLE qualified type word (the decl chunk is too greedy here:
    # its template-arg word class includes ',', so it crosses parameter
    # boundaries and captures the previous parameter as the type)
    for t in texts:
        m = re.search(
            r"(?:^|[(,])\s*(?:const\s+)?"
            r"([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*(?:<[^<>]*>)?)"
            rf"\s*[&*]*\s*(?:[\w:]+::)?{base}\b",
            t, re.MULTILINE)
        if m:
            typ = m.group(1).strip()
            if typ and typ not in ("auto", "var") and len(typ) <= 48:
                return typ
    return ""


def seed_from_lines(lines, *, source: str = "unit_replayed",
                    path: str = "", related: str = "") -> SymbolSeed | None:
    """The first classifiable seed in a region's lines (S30-234's
    typed replacement for the bare symbol_from_lines callers that
    need the role)."""
    for raw in lines or ():
        seed = classify_line(raw or "")
        if seed is not None:
            seed.source = source
            seed.source_region = path
            seed.related_unresolved = related
            return seed
    return None


#: S31-5 (S30-244's registration): the GENERIC member names — container/
#: API boilerplate with hundreds-to-thousands of tree hits, whose scans
#: drown and whose screens cannot discriminate (size/IsValid/values were
#: the observed brief-less terminators). A unit carrying a more SPECIFIC
#: seedable name seeds THAT one; a generic name is the fallback, never
#: the preference.
GENERIC_MEMBERS = frozenset({
    "size", "count", "length", "len", "capacity", "empty",
    "values", "value", "items", "keys", "entries",
    "name", "id", "type", "data", "index", "key",
    "begin", "end", "front", "back", "at", "get", "set",
    "valid", "IsValid", "empty", "to_string", "ToString", "c_str",
})


def _unit_seed(unit) -> SymbolSeed | None:
    """The unit's TYPED seed (S30-234). Priority: the structural
    layer's ENCLOSING_SYMBOL (computed for the whole file — present
    even when the unit is a body fragment with no definition head of
    its own; role definition), then the first classifiable line in
    the unit's sides (the REPLAYED side leads: it is the incoming
    evolution). A keyword-shaped line classifies to None — `for` is
    not an entity.

    S31-5: within a side, the first SPECIFIC seed wins over an earlier
    GENERIC one (the down-weighting) — the first generic seed is kept
    as the fallback for sides that offer nothing else. Order within
    each class is line order, so proximity to the conflict's head is
    still respected."""
    enc = (getattr(unit, "enclosing_symbol", None) or "").strip()
    path = getattr(unit, "path", "") or ""
    if enc:
        return SymbolSeed(spelling=enc.split("::")[-1].strip(),
                          syntactic_role=ROLE_DEFINITION,
                          source="structural_enclosing",
                          source_region=path,
                          enclosing_scope=enc)

    def _annotate(seed):
        # S31-3: the receiver's declared type, deterministic and
        # file-derived — names the owner in member questions
        try:
            seed.receiver_type = resolve_receiver_type(seed, unit)
        except Exception:  # noqa: BLE001 — annotation is advisory
            pass
        return seed

    fallback = None
    for side_name in ("replayed", "current"):
        side = getattr(unit, side_name, None)
        text = getattr(side, "text", "") or ""
        for raw in text.splitlines():
            seed = classify_line(raw or "")
            if seed is None:
                continue
            seed.source = f"unit_{side_name}"
            seed.source_region = path
            seed = _annotate(seed)
            if seed.spelling in GENERIC_MEMBERS:
                if fallback is None:
                    fallback = seed  # the first generic, kept for later
                continue
            return seed  # the first SPECIFIC seed wins
    return fallback


def _seed_symbol(unit) -> str:
    """The unit's seed spelling, or '' (the typed path is
    :func:`_unit_seed`; this stays as the string face for the
    standalone seat and the existing pins)."""
    seed = _unit_seed(unit)
    return seed.spelling if seed is not None else ""


def investigation_seat(unit, worktree_root: str,
                       client: SystemOneClient | None = None,
                       journal=None, *, step: int | None = None,
                       cache: dict | None = None,
                       max_rounds: int = 2) -> str:
    """THE FIRST LIVE MILESTONE SEAT: one investigation per unit, wired
    by the orchestrator into the ResolveContextBuilder (the S31-1 rename).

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
            max_rounds=max_rounds,
            base_text=(getattr(getattr(unit, "base", None), "text", "")
                       or ""))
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
        # RR-N-17: the seed symbol must ride the cached state — the
        # retry hook's revise_strategy call scopes its evidence snapshot
        # by it (RR-F-09's law; the sibling sites pass it, this one
        # dropped it, and every revision snapshot ran unit-blind).
        cache[unit_id] = SeatState(graph=res.graph, strategy=strategy,
                                   brief=brief, symbol=symbol)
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
    # RR-F-09: the unit's seed symbol — scopes strategy (re-)synthesis
    # to THIS unit's hypotheses (the graph itself is shared).
    symbol: str | None = None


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
    # RR-N-17: symbol= scopes the revision snapshot to THIS unit's
    # hypotheses (RR-F-09's law — the sibling site passes it; without it
    # every unit's claims dump into the revised brief).
    state.strategy = revise_strategy(state.strategy, revision,
                                     graph=state.graph,
                                     symbol=state.symbol)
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

def _unit_seed_v2(unit) -> SymbolSeed | None:
    """The multi-source TYPED seed (S30-206's finding, S30-234's
    typing): the structural layer's enclosing_symbol, then
    structural_metadata's enclosing_node_signature (the mid-token
    split's origin — now the boundary-safe chunk), then the sides'
    first classifiable line. Keywords reject everywhere."""
    enc = (getattr(unit, "enclosing_symbol", None) or "").strip()
    path = getattr(unit, "path", "") or ""
    if enc:
        return SymbolSeed(spelling=enc.split("::")[-1].strip(),
                          syntactic_role=ROLE_DEFINITION,
                          source="structural_enclosing",
                          source_region=path, enclosing_scope=enc)
    meta = getattr(unit, "structural_metadata", None) or {}
    sig = (meta.get("enclosing_node_signature") or "").strip()
    if sig:
        m = re.match(rf"\s*(?:{_RET_TYPE_CHUNK})?"
                     r"(?:[\w:<>,\s]*::)?([A-Za-z_]\w*)\s*\(", sig)
        if m and m.group(1) and len(m.group(1)) > 2:
            name = m.group(1).split("::")[-1]
            if name not in KEYWORD_STOPLIST:
                return SymbolSeed(
                    spelling=name, syntactic_role=ROLE_DEFINITION,
                    source="structural_signature", source_region=path,
                    enclosing_scope=sig)
    return _unit_seed(unit)


def _seed_symbol_v2(unit) -> str:
    """The v2 seed SPELLING, or '' (typed face: _unit_seed_v2)."""
    seed = _unit_seed_v2(unit)
    return seed.spelling if seed is not None else ""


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
        #: (subject path, seed symbol) -> chosen Correspondence (the
        #: registry; the never-restart law's index). RR34-24: keyed
        #: by the PAIR — the bare-symbol key served unit B (net.cpp)
        #: unit A's (io.cpp) accumulated answer for the same-named
        #: seed and composed B's subject with A's chosen object
        #: without re-investigation.
        self.registry: dict[tuple[str, str], Correspondence] = {}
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
                   source: str, note: str = "",
                   role: str = "", related_unresolved: str = "") -> None:
        """A structural signal (a patch_map residual, an arity pair)
        offers a seed for a path. Idempotent per (symbol, source).
        S30-234: the offer is TYPED — the role and the unresolved
        context ride the entry (the note was dead data before; it is
        now the related_unresolved the T3 gates read)."""
        if not path or not symbol:
            return
        entries = self.seed_queue.setdefault(path, [])
        if any(e["symbol"] == symbol and e["source"] == source
               for e in entries):
            return
        entries.append({"symbol": symbol, "source": source,
                        "note": note, "role": role,
                        "related_unresolved": related_unresolved or note})

    def _queued_seed(self, path: str) -> str:
        """The first offered symbol for a path ('' when none)."""
        for e in self.seed_queue.get(path, ()):
            if e.get("symbol"):
                return e["symbol"]
        return ""

    def _anchored_initial(self, loop, seed, context_lines, unit,
                          unit_id, step, base_text: str = ""):
        """S30-237: the anchored start. Returns (correspondences,
        identity_site, note): qualified references get the
        DETERMINISTIC pre-search first — when the qualifier's
        declaration exists AND the referenced member is present in
        its region AND (when a base exists) the whole reference
        already resolved in base, the question closes with ZERO asks
        (the identity tuple); otherwise the found declaration sites
        become the screen's candidates. The other anchored role asks
        ONE acquisition question (decision mode) or runs the role's
        actions in deterministic order (B-mode), the first action
        with findings supplying the candidates."""
        symbol = seed.spelling
        role = seed.syntactic_role
        if role == ROLE_QUALIFIED_REFERENCE:
            try:
                hits = loop.expander.expand("moved_to_object",
                                            symbol).hits
            except Exception:  # noqa: BLE001 - best-effort
                hits = []
            if hits:
                h0 = hits[0]
                site = (h0.anchor.repo_path, h0.anchor.line or 1)
                member = getattr(seed, "member", "")
                # S30-245: a full-path member (crate::a::b) is CONTEXT —
                # presence checks look for the ITEM name (the spelling)
                if "::" in member:
                    member = symbol
                if member:
                    region_ok = base_ok = False
                    try:
                        f = (loop.expander.root
                             / h0.anchor.repo_path)
                        if f.is_file():
                            fl = f.read_text(
                                encoding="utf-8",
                                errors="replace").split("\n")
                            lo = max(0, (h0.anchor.line or 1) - 12)
                            hi = min(len(fl), (h0.anchor.line or 1) + 12)
                            region = "\n".join(fl[lo:hi])
                            region_ok = bool(re.search(
                                rf"\b{re.escape(member)}\b", region))
                    except Exception:  # noqa: BLE001 - best-effort
                        region_ok = False
                    base_ok = (not base_text) or bool(
                        re.search(rf"\b{re.escape(member)}\b",
                                  base_text))
                    if region_ok and base_ok:
                        return ([], site,
                                f"{symbol}::{member} resolves "
                                f"unchanged")
                return ([Correspondence(
                    symbol=symbol, repo_path=h.anchor.repo_path,
                    line=h.anchor.line or 1, line_text=h.line_text,
                    chosen_by=DETERMINISTIC,
                    evolved_symbol=h.anchor.symbol) for h in hits],
                        None, "")
        actions = list(ROLE_ACTIONS.get(role, ()))
        tried: list[str] = []
        for _ in range(2):  # bounded: two acquisition rounds
            action = None
            if loop._decide and actions:
                out = loop._ask(loop._acquisition_question(
                    seed, tried, context_lines))
                if out.ok and out.answer is not None:
                    choice = out.answer.choice
                    if choice == STOP_INVESTIGATING:
                        self._decline(unit, unit_id,
                                      "anchored:honest_stop", step)
                        return [], None, "declined"
                    if (choice != VERDICT_INSUFFICIENT_EVIDENCE
                            and choice in actions):
                        action = choice
            if action is None:
                if not actions:
                    break
                action = actions[0]  # the deterministic order
            tried.append(action)
            actions.remove(action)
            strategy = InvestigationLoop.STRATEGY_FOR_ACTION.get(action)
            if strategy is None:
                continue
            try:
                hits = loop.expander.expand(strategy, symbol).hits
            except Exception:  # noqa: BLE001 - best-effort
                hits = []
            if strategy == "removed":
                # S30-245: VERIFY_ABSENCE runs for its VERDICT only —
                # its OCCURRENCE list (use-sites, the shakedown's
                # for-loop candidates) never seeds the screen. Present
                # -> continue to the next action; absent -> the honest
                # deterministic outcome: the member does not exist in
                # the current tree.
                if not hits:
                    self._decline(unit, unit_id,
                                  "anchored:member_absent", step)
                    return [], None, "declined"
                continue
            if hits:
                return ([Correspondence(
                    symbol=symbol, repo_path=h.anchor.repo_path,
                    line=h.anchor.line or 1, line_text=h.line_text,
                    chosen_by=DETERMINISTIC, strategy=strategy,
                    evolved_symbol=h.anchor.symbol) for h in hits],
                        None, "")
        return [], None, ""

    def _queued_seed_entry(self, path: str) -> dict | None:
        """The first offered TYPED entry for a path (the role and the
        unresolved context ride it; None when the queue is empty)."""
        for e in self.seed_queue.get(path, ()):
            if e.get("symbol"):
                return e
        return None

    # --- the seat ---------------------------------------------------------
    def brief_for(self, unit, *, step: int | None = None) -> str:
        unit_id = (getattr(unit, "unit_id", None)
                   or getattr(unit, "id", None) or None)
        if unit_id is not None and unit_id in self.unit_states:
            return self.unit_states[unit_id].brief
        subject_path = getattr(unit, "path", "") or ""
        # S30-234: the TYPED seed — the unit's own first, the offered
        # queue entry second (the role and the unresolved context ride
        # both; the spelling drives today's flow, the role drives the
        # T3/T5 gates)
        seed = _unit_seed_v2(unit)
        if seed is not None:
            seed.source_region = seed.source_region or subject_path
        else:
            entry = self._queued_seed_entry(subject_path)
            if entry is not None:
                seed = SymbolSeed(
                    spelling=entry["symbol"],
                    syntactic_role=entry.get("role") or "",
                    source=entry.get("source") or "queue",
                    source_region=subject_path,
                    related_unresolved=(
                        entry.get("related_unresolved")
                        or entry.get("note") or ""))
        symbol = seed.spelling if seed is not None else ""
        if not symbol or not subject_path:
            # NOT memoized: a decline is queue-sensitive (a later
            # offer_seed on this path must be able to answer it), and
            # the re-extraction is a cheap regex on the next build.
            self._decline(unit, unit_id, "no_seed" if not symbol
                          else "no_path", step)
            return ""
        # S30-235's ACTIONABILITY GATE — the four deterministic
        # questions BEFORE any ask. (a) THE UNRESOLVED ANCHOR: a real
        # conflict unit (marker span), a queued residual's reason, or
        # a recent failure signal on this path; a seed with none of
        # them is an arbitrary token and declines. (b) THE
        # UNCERTAINTY: stated role-specifically (never "find the
        # evolved form of an arbitrary token"). (c) THE CONSEQUENCE:
        # the identity gate is its strongest instance (a deterministic
        # outcome and zero asks); otherwise the brief changes the
        # resolve prompt. (d) THE EVIDENCE SURFACE: candidates, or
        # signals, or a residual — checked below, ahead of the loop.
        # the offer's SOURCE is itself anchor provenance: every
        # production offer comes from an unresolved artifact (a
        # patch-map residual, an arity mismatch), even when a legacy
        # caller passed no note
        _ANCHORING_SOURCES = frozenset({
            "patch_map_residual", "arity_pair"})
        anchor = ((seed.related_unresolved or "")
                  or (self.recent_signals.get(subject_path) and
                      "recent failure evidence" or "")
                  or (getattr(unit, "marker_span", None) is not None
                      and "conflict marker block" or "")
                  or ((seed.source in _ANCHORING_SOURCES)
                      and f"{seed.source} signal" or ""))
        if not anchor:
            self._decline(unit, unit_id, "gate:no_unresolved_anchor",
                          step)
            return ""
        uncertainty = uncertainty_phrase(seed, symbol)
        cached_branch = False
        chosen = self.registry.get((subject_path, symbol))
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
            anchored_identity = None
            if (seed is not None
                    and seed.syntactic_role in _ANCHORED_ROLES):
                # the expression-anchored start: acquisition FIRST,
                # relationship question only with findings in hand
                initial, anchored_identity, anchored_note = (
                    self._anchored_initial(
                        loop, seed,
                        [uncertainty] + _unit_evidence_lines(
                            unit, symbol, unresolved=(
                                seed.related_unresolved or "")),
                        unit, unit_id, step,
                        base_text=(getattr(
                            getattr(unit, "base", None), "text", "")
                            or "")))
                if anchored_identity is not None:
                    res = InvestigationResult()
                    res.identity_site = anchored_identity
                    res.notes.append(
                        f"identity: {anchored_note} ({anchored_identity[0]}"
                        f":{anchored_identity[1]}) — zero asks")
                    self.investigations += 1
                    brief = (f"advisory: the investigation found "
                             f"{anchored_note} (at "
                             f"{anchored_identity[0]}:"
                             f"{anchored_identity[1]}); the conflict "
                             "is not an evolution of this reference.")
                    self._journal_event(
                        step, subject_path, symbol, res,
                        cached=False, brief_rendered=True, seed=seed,
                        gate={"anchor": anchor,
                              "uncertainty": uncertainty})
                    state = SeatState(graph=self.graph, strategy=None,
                                       brief=brief)
                    if unit_id is not None:
                        self.unit_states[unit_id] = state
                    return brief
                if not initial:
                    if anchored_note != "declined":
                        self._decline(unit, unit_id,
                                      "anchored:no_evidence", step)
                    return ""
            else:
                initial = loop.initial_candidates(symbol)
            signals = self.recent_signals.get(subject_path, [])
            if not initial and not signals and not (
                    seed.related_unresolved):
                # (d) with nothing to screen, no signal to explain and
                # no residual grounding the seed, no answer can change
                # what the resolver knows
                self._decline(unit, unit_id, "gate:no_evidence_surface",
                              step)
                return ""
            try:
                res = loop.investigate(
                    symbol, initial,
                    subject_path=subject_path,
                    context_lines=(
                        [uncertainty]
                        + _unit_evidence_lines(
                            unit, symbol,
                            unresolved=(seed.related_unresolved
                                        or "" if seed is not None
                                        else ""))
                        + [f"recent failure evidence:\n{s}"
                           for s in signals[:3]]),
                    max_rounds=2,
                    base_text=(getattr(
                        getattr(unit, "base", None), "text", "")
                        or ""))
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
                    self.registry[(subject_path, symbol)] = c
                # every correspondence composes into the SHARED graph
                self._compose(subject_path, symbol, c)
        strategy = None
        brief = ""
        if res.identity_site is not None:
            # the identity gate closed the question deterministically:
            # the honest advisory is that the symbol is UNCHANGED and
            # the conflict is elsewhere — never a MOVED_TO story
            brief = (f"advisory: the investigation found {symbol!r} "
                     f"unchanged (defined at {res.identity_site[0]}:"
                     f"{res.identity_site[1]}); the conflict is not an "
                     "evolution of this symbol.")
            self._journal_event(step, subject_path, symbol, res,
                                cached=cached_branch,
                                brief_rendered=True, seed=seed,
                                gate={"anchor": anchor,
                                      "uncertainty": uncertainty})
            state = SeatState(graph=self.graph, strategy=None, brief=brief,
                               symbol=symbol)
            if unit_id is not None:
                self.unit_states[unit_id] = state
            return brief
        try:
            from capybase.repair_strategy import (
                STRATEGY_UNKNOWN, synthesize_from_graph)
            # RR-F-09: symbol-scoped synthesis — the shared graph's
            # global best() would hand this unit whatever OTHER unit's
            # story outranks its own symbol's.
            strategy = synthesize_from_graph(self.graph, symbol=symbol)
            if strategy is not None and strategy.kind != STRATEGY_UNKNOWN:
                from capybase.repair_strategy import render_brief
                brief = render_brief(strategy)
        except Exception:  # noqa: BLE001 - fail-open
            strategy, brief = None, ""
        # S31-4: THE DOUBT ADVISORY (0113's composed-but-unrendered brief).
        # A DECISION-chosen correspondence whose claim confirmation could
        # not decide composes INSUFFICIENT — and the whole investigation
        # used to vanish with it: a real evolved site, found and chosen,
        # never reached the resolver (the trial-3 C-arm flight: one ask,
        # a site chosen at compiled_grammar.hpp:23, brief_rendered FALSE).
        # THE LAW carries: the doubt rides IN the brief — the sites are
        # named as LEADS with the undecidable confirmation explicit, never
        # asserted, never instructed. Contradicted choices stay out (a
        # refuted site is not a lead); B-mode/deterministic picks keep
        # today's no-brief behavior (nothing was decision-chosen).
        if not brief:
            leads = [c for c in res.correspondences
                     if getattr(c, "chosen_by", "") == DECISION
                     and getattr(c, "doubted", False)]
            if leads:
                lines = [
                    f"advisory: the investigation found candidate evolved "
                    f"form(s) for {symbol!r}. The decision screen chose "
                    "them, but the claim confirmation COULD NOT DECIDE — "
                    "treat these as leads to check, not facts:",
                ]
                for c in leads[:3]:
                    lines.append(
                        f"  - {c.evolved_symbol or symbol} at "
                        f"{c.repo_path}:{c.line} — "
                        f"{(c.line_text or '').strip()[:120]}")
                lines.append(
                    "These sites are repository-scanned evidence; the "
                    "merge must not assume them true.")
                brief = "\n".join(lines)
        self._journal_event(step, subject_path, symbol, res,
                            cached=cached_branch,
                            brief_rendered=bool(brief), seed=seed,
                            gate={"anchor": anchor,
                                  "uncertainty": uncertainty})
        state = SeatState(graph=self.graph, strategy=strategy, brief=brief,
                               symbol=symbol)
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
                    # RR-F-09: the site is already composed — but THIS
                    # unit's call site may carry arity facts the first
                    # composition's probe never saw (the arity diff is
                    # PER-SITE; the old early return dropped it). Compose
                    # the NOVEL arity claims into the existing hypothesis.
                    loop = InvestigationLoop(
                        self.client, SearchExpander(self.worktree_root))
                    _existing = {
                        (cv2.claim.predicate, cv2.claim.obj.symbol)
                        for cv2 in h.claims}
                    for extra in loop._arity_claims(symbol, chosen):
                        if ((extra.claim.predicate,
                             extra.claim.obj.symbol)
                                not in _existing):
                            h.claims.append(extra)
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
                       cached, brief_rendered=False, seed=None,
                       gate: dict | None = None):
        if self.journal is None:
            return
        try:
            fabric_records = [
                _correspondence_record(symbol, c) for c in
                res.correspondences]
            self.journal.emit("semantic_investigation", {
                "symbol": symbol,
                "seed_role": (seed.syntactic_role if seed is not None
                              else None),
                "seed_source": (seed.source if seed is not None else None),
                "gate": (gate or {}),
                "identity_site": (list(res.identity_site)
                                  if res.identity_site else None),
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
        # RR-F-12: cache NON-EMPTY briefs only — an empty decline
        # (no seed in scope yet, no queue entry) was cached forever
        # and later seeds never re-asked.
        if brief:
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
        # RR-F-12: the file-level briefs are DERIVED from the graph this
        # revision just changed — a cached pre-refutation brief served
        # forever otherwise.
        self._file_briefs.clear()
        implicated = claims_for_strategy(state.strategy, self.graph)
        if not implicated:
            return None
        cx = Counterexample(
            strategy_kind=state.strategy.kind,
            failure_signals=[m for m in failure_messages if m],
            attempt_no=state.revisions + 1,
            implicated_identities=implicated)
        revision = revise(self.graph, cx)
        # RR-F-24: mirror the sibling revise (the SeatState path) —
        # attempt_no counts THIS unit's revisions, and the revision
        # itself increments the counter (len(unit_states) was the
        # count of tracked UNITS: wrong from the first revision
        # whenever >1 unit is under investigation, and never moved).
        state.revisions += 1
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
            # RR34-24: pair-keyed — drop EVERY path's entry for the
            # re-entered symbol (the sweep names the symbol; the
            # refutation law is symbol-wide).
            _subj = reentry.get("subject")
            for _key in [k for k in self.registry
                         if k[1] == _subj]:
                self.registry.pop(_key, None)
        state.strategy = revise_strategy(
            state.strategy, revision, graph=self.graph,
            symbol=getattr(state, "symbol", None))
        state.brief = render_brief(state.strategy)
        # EVERY unit's brief re-renders from the shared graph (their
        # states hold the same graph object; only strategy/brief stale)
        # — RR-F-09: each from ITS OWN symbol's hypotheses, not every
        # unit's claims dumped into every brief.
        for other in self.unit_states.values():
            if other is state or other.strategy is None:
                continue
            try:
                other.strategy = revise_strategy(
                    other.strategy, revision, graph=self.graph,
                    symbol=getattr(other, "symbol", None))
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


def _unit_evidence_lines(unit, symbol: str = "",
                         unresolved: str = "") -> list[str]:
    """The unit's relationship-specific evidence for the question
    STATE (S30-226 gave the model something; S30-236 makes it
    RELEVANT): only side spans CONTAINING the seed ride — an excerpt
    the symbol never touches is filler, and filler forces the model
    to invent relationships. Sides are versioned by their role in the
    replay (SOURCE BEFORE / TARGET / SOURCE AFTER), and the state
    closes with the UNRESOLVED line — what actually diverged. When no
    side contains the symbol (a structural seed), the replayed head
    rides, honestly tagged — never silence, never unrelated filler."""
    lines = []
    path = getattr(unit, "path", None)
    if path:
        lines.append(f"conflict file: {path}")
    lang = getattr(unit, "language", None)
    if lang:
        lines.append(f"language: {lang}")
    bare = (symbol.split("::")[-1] if symbol else "")
    sides = (("base", "SOURCE BEFORE"), ("current", "TARGET"),
             ("replayed", "SOURCE AFTER"))
    shown_any = False
    for side_name, label in sides:
        side = getattr(unit, side_name, None)
        text = (getattr(side, "text", "") or "").strip()
        if not text:
            continue
        all_lines = text.split("\n")
        first = next((i for i, ln in enumerate(all_lines)
                      if bare and bare in ln), None)
        if first is None:
            continue  # this side never touches the symbol — not filler
        lo, hi = max(0, first - 2), min(len(all_lines), first + 3)
        lines.append(f"{label} (window around the {bare!r} occurrence):\n"
                     + "\n".join(all_lines[lo:hi]))
        shown_any = True
    if not shown_any:
        repl = (getattr(getattr(unit, "replayed", None), "text", "")
                or "").strip()
        if repl:
            lines.append("SOURCE AFTER (no symbol occurrence; head "
                         "shown):\n" + "\n".join(repl.split("\n")[:3]))
    if unresolved:
        lines.append(f"unresolved: {unresolved}")
    elif path:
        lines.append("unresolved: the replayed change does not apply "
                     "cleanly to the evolved region")
    return lines[:13]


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
    """The first seed SPELLING in a region's lines (the F1b extractor
    for residual/arity text). S30-234: the extraction is the typed
    classifier — keywords reject, roles classify — and this stays as
    the string face. Definition-shaped lines still lead (the
    classifier's shape order); a `;` no longer blinds the extractor
    to constructor declarations."""
    seed = seed_from_lines(lines, source="region_lines")
    return seed.spelling if seed is not None else ""


def _is_vendored(repo_path: str) -> bool:
    """S30-237: vendored/bundled code — third_party/, vendor/,
    external/ path segments. Vendor code is not prohibited, but it
    must not surface as a candidate merely because an unrelated token
    matched (the jemalloc-for-a-parser-loop exhibit)."""
    segs = set((repo_path or "").lower().replace("\\", "/").split("/"))
    return bool(segs & {"third_party", "vendor", "vendored",
                        "external", "externals"})


def _site_marker(repo_path: str) -> str:
    """C4: the candidate's file class — a header candidate matching
    the replayed signature is stronger evidence; the model could not
    see file class before. S30-237: vendored code is MARKED (the
    jemalloc class dies by disclosure and ordering, not by
    prohibition)."""
    if _is_vendored(repo_path):
        return "[vendored]"
    p = (repo_path or "").lower()
    if p.endswith((".h", ".hpp", ".hh")):
        return "[header]"
    if p.endswith((".cpp", ".cc", ".cxx", ".c")):
        return "[impl]"
    if p.endswith(".rs"):
        return "[rust-source]"
    return "[source]"
