"""The unit loop's accept seats — pins.

The loop's contract, stated where the accepts live: the validation on
an outcome is the accepted text's own verdict, an accept marks the
journal with ``candidate_accepted`` the way its siblings do, and a
seat that declines by catching an exception records what it caught.
Synthetic code only; no corpus text.
"""

from types import SimpleNamespace as NS

from capybase.orchestrator import Orchestrator


class _RecJournal:
    def __init__(self):
        self.events = []
        self.swallowed = []

    def emit(self, event, payload, **kw):
        self.events.append((event, payload))

    def emit_swallowed(self, exc, *, seat, path=None, **kw):
        self.swallowed.append((seat, exc))


def _orch(journal):
    orch = object.__new__(Orchestrator)
    orch.journal = journal
    orch.step = 1
    orch.config = NS(journal=NS(enabled=False, store_validations=False))
    orch._journal_validation = Orchestrator._journal_validation.__get__(orch)
    orch._note_swallowed = Orchestrator._note_swallowed.__get__(orch)
    return orch


def _unit():
    return NS(unit_id="src/cfg.py:u1", path="src/cfg.py")


def _engine(temps_text):
    """A stand-in resolution engine drawing one candidate per ask."""
    draws = []

    def propose(unit, context, temperature_override=None, n_samples=1):
        draws.append(temperature_override)
        text = temps_text.get(temperature_override)
        if text is None:
            return []
        return [NS(candidate_id=f"c{temperature_override}",
                   resolved_text=text)]

    standin = NS(propose=propose)
    standin.draws = draws
    return standin


_COMPILE_FAILURES = [NS(validator="compile_gate", message=None)]


# ----------------------------------------------------------- best-of-N seat

def test_best_of_n_seat_validates_like_its_siblings():
    """The best-of-N seat runs each drawn candidate through the shared
    verifier, journals the verdict, and hands a passing candidate to
    the accept seat. Before the fix the seat called a validator
    attribute that exists nowhere: the lookup raised, the bare
    ``except Exception: continue`` ate it, and the seat returned None
    on every entry — two model calls per entry and no accept possible."""
    journal = _RecJournal()
    orch = _orch(journal)
    unit = _unit()
    engine = _engine({0.4: "PASS_04"})
    orch.resolution_engine = engine
    verified = []

    def _verify(u, c, **k):
        verified.append(c.candidate_id)
        return NS(passed=(c.resolved_text == "PASS_04"),
                  hard_failures=[])

    orch.verification = NS(verify=_verify)
    pair = Orchestrator._r3_best_of_n(
        orch, unit, NS(), base_candidate=NS(),
        failures=_COMPILE_FAILURES)
    assert pair is not None, "best-of-N returned None: no accept possible"
    cand, validation = pair
    assert cand.resolved_text == "PASS_04"
    assert validation.passed
    assert engine.draws == [0.4]          # the passing draw wins immediately
    assert verified == ["c0.4"]
    kinds = [e[0] for e in journal.events]
    assert "candidate_validated" in kinds
    assert "r3_best_of_n_accept" in kinds


def test_best_of_n_seat_records_what_it_swallows():
    """A raise inside the seat is noted with ``_note_swallowed`` under
    the seat's name, not eaten silently."""
    journal = _RecJournal()
    orch = _orch(journal)
    unit = _unit()
    engine = _engine({0.4: "text a", 0.6: "text b"})
    orch.resolution_engine = engine

    def _verify(u, c, **k):
        raise RuntimeError("verifier exploded")

    orch.verification = NS(verify=_verify)
    pair = Orchestrator._r3_best_of_n(
        orch, unit, NS(), base_candidate=NS(),
        failures=_COMPILE_FAILURES)
    assert pair is None
    assert engine.draws == [0.4, 0.6]     # the swallow still falls through
    assert any(seat == "r3_best_of_n"
               for seat, _exc in journal.swallowed)
