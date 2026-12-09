"""One decision client per session — the seats borrow it.

The Budget (the whole-session question ceiling, the ask wall, the
circuit breaker) and the replay cache live on the CachedClient.
Per-seat clients meant seven session ceilings and seven caches: the
same wire body asked through two seats paid the wire twice, and a
sampling endpoint could answer the twins differently. Every seat
borrows the orchestrator's ONE ``_decision_client`` (built once,
where the session builds the investigator's client). This pin drives
the seats' door and a real asking seat (the blame adjudication)
against a counting client: the ask lands in that client and its one
budget, and no seat builds a private one.
"""

from __future__ import annotations

from types import SimpleNamespace as NS

from capybase.orchestrator import Orchestrator


class _CountingClient:
    """One ask = one budget charge, recorded."""

    def __init__(self) -> None:
        self.asks = []
        self.budget = NS(session_asks=0)

    def ask(self, question, *, unit_key="session", **_kw):
        self.asks.append((getattr(question, "key", None), unit_key))
        self.budget.session_asks += 1
        from capybase.decisions import DecisionOutcome
        return DecisionOutcome(ok=False, error="transport_down",
                               question=question)


class _Journal:
    def __init__(self):
        self.events = []

    def emit(self, etype, payload, **kw):
        self.events.append((etype, payload))


class _Feats:
    blame_screen = True
    blame_adjudication_decision = True


class _Config:
    def __init__(self):
        self.features = _Feats()
        self.systemone = None


class _Git:
    def __init__(self, staged):
        self._staged = staged

    def read_stage_blob(self, path, stage):
        assert stage == 0
        return self._staged.get(path, "").encode()


class _BlameOrch:
    """The blame seat's minimum self — the D band: an error in a file
    OUTSIDE the merged paths whose missing symbol IS inside the
    merge's power (it sits in the authored content), so the
    deterministic screen declines and the ONE adjudication ask fires."""

    def __init__(self):
        self.config = _Config()
        self.journal = _Journal()
        self.git = _Git({"src/generated/schema.h": "int helper;\n"})
        self.step = 2
        self._seam_entry_diagnostics = [
            "src/sibling/consumer.c:9:3: error: 'helper' undeclared "
            "(first use in this function)"]
        self._merged = ["src/generated/schema.h"]
        self._both_sides = {"src/generated/schema.h": (
            "int helper;\n", "int helper;\nint extra;\n")}
        self._decision_client = _CountingClient()

    def _step_merged_paths(self, result):
        return list(self._merged)


class _NoOracleResult:
    """The no-oracle law: any oracle-shaped read fails the test."""

    def __getattr__(self, name):
        raise AssertionError(f"touched result.{name}")


def test_two_seats_borrow_one_client_and_one_budget(monkeypatch):
    import capybase.decisions as dec
    from capybase.blame_screen import blame_ladder_skip

    built = []

    def _fresh(cfg):
        built.append(cfg)
        return _CountingClient()

    # the factory yields a FRESH client per call — the per-seat world
    monkeypatch.setattr(dec, "build_client", _fresh)

    orch = _BlameOrch()
    # seat door A: the accessor the decision seats borrow through
    client_a = Orchestrator._seats_client(orch)
    assert client_a is orch._decision_client
    # seat B: the blame adjudication seat asks through the same orch
    out = blame_ladder_skip(orch, _NoOracleResult(), orch._both_sides)
    assert out is None                      # the ask declined; ladder runs
    shared = orch._decision_client
    assert len(shared.asks) == 1            # the blame seat's one ask
    assert shared.budget.session_asks == 1  # charged to the ONE budget
    assert built == []                      # no seat built a private client
