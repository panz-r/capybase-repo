"""The template-fill rung tries every proven family, not just the first.

One cluster can mine several families whose pattern needs a parameter.
A fill that fails on the first family says nothing about the second,
so the loop moves on; only a transport error ends the rung, since the
same error would answer every later ask too.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.orchestrator import Orchestrator


class _Journal:
    def __init__(self) -> None:
        self.events = []

    def emit(self, name, payload, **kw):
        self.events.append((name, payload))


class _Client:
    """Answers each ask in turn."""

    def __init__(self, replies) -> None:
        self.replies = list(replies)
        self.asks = 0

    def complete(self, **kw):
        self.asks += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(text=reply)


def _orch(replies):
    orch = object.__new__(Orchestrator)
    orch.journal = _Journal()
    orch.step = 1
    orch.config = SimpleNamespace(model=SimpleNamespace(model="m"))
    return orch, _Client(replies)


# Two argument-addition families. Each has two agreeing exemplars, so
# each carries the "consistent exemplars" corroborator on its own.
_A_FILLS = [
    ("e1", "src/a.py", '    run(a, b)', '    run(a, b, limit)'),
    ("e2", "src/a.py", '    run(c, d)', '    run(c, d, limit)'),
]
_B_FILLS = [
    ("e3", "src/a.py", '    send(x)', '    send(x, retries)'),
    ("e4", "src/a.py", '    send(y)', '    send(y, retries)'),
]

# The candidate: the stale call shapes still in the code, and the new
# argument names defined so nothing the gate needs is missing.
_CAND = "\n".join([
    "limit = 1",
    "retries = 2",
    "def run(a, b):",
    "    pass",
    "def send(x):",
    "    pass",
    "run(c, d)",
    "send(y)",
])


def _edits(rows):
    from capybase.repair_graph import CandidateEdit

    return tuple(
        CandidateEdit(id=i, file=f, span=(7, 7), before=b, after=a)
        for i, f, b, a in rows)


def _cluster(edits):
    from capybase.repair_graph import RepairCluster

    return RepairCluster(
        diagnostic="src/a.py:7: run() missing 1 required positional argument",
        symbols=("run",), edits=edits, obligations=(), residuals=(),
        files=(), context_chars=0, capped=False)


def _graph():
    from capybase.repair_graph import build_repair_graph

    return build_repair_graph(
        candidate_texts={"src/a.py": _CAND}, edits=[])


def _call(orch, client, edits):
    from types import SimpleNamespace as NS

    diag = NS(message=orch.journal and "run", path="src/a.py", line=7)
    return orch._model_template_fill(
        _cluster(edits), _graph(), diag, {"src/a.py": _CAND}, client)


def test_a_failed_fill_on_one_family_moves_to_the_next():
    orch, client = _orch([
        '{"fill": ""}',            # family A: no usable fill
        '{"fill": "retries"}',     # family B: a usable fill
    ])
    out = _call(orch, client, _edits(_A_FILLS + _B_FILLS))
    assert out, "the second family's ask was never made"
    assert client.asks == 2
    assert out[0].mechanism == "template_fill_argument_addition"
    reasons = [p["reason"] for n, p in orch.journal.events
               if n == "causal_repair_model_declined"]
    assert reasons == ["no usable fill"]


def test_a_transport_error_ends_the_rung():
    orch, client = _orch([RuntimeError("down")])
    assert _call(orch, client, _edits(_A_FILLS + _B_FILLS)) == []
    assert client.asks == 1
    assert [n for n, _ in orch.journal.events] == [
        "causal_repair_model_error"]
