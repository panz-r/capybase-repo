"""RR58-04 + RR58-05 — the parse family's two residuals, closed by
CONTENT BINDING (RR57-40's blueprint, finally implemented).

RR58-04 (`_component_merge_ask`): faces 1 and 3 were open — (1) a
reply whose merge embeds a fenced example tears at the inner fence
and the longest fragment is the example's torn HEAD half, staged as
the merge (`def second` silently gone); (3) an aside fence longer
than the merge staged the ASIDE. The fix: the selected fence must
carry at least one significant line from EACH side's body.

RR58-05 (the single-region envelope): the old envelope staged
EVERYTHING between the first and last fence line — including model
commentary between the merge fence and an aside fence — and on the
route's no-compile-gate markdown/docs heart the prose shipped as the
region. The fix (`_envelope_merge_fence`): the earliest fence pair
whose body intersects BOTH arms; an embedded example rides inside it
when the both-arm lines span across it, and the prose+aside never
do.
"""
from types import SimpleNamespace as NS

from capybase.orchestrator import (
    Orchestrator, _envelope_merge_fence)


CUR = "def first():\n    return 1\n\ndef second():\n    return 2\n"
REP = "def first():\n    return 10\n\ndef second():\n    return 20\n"
MERGED = "def first():\n    return 1\n\ndef second():\n    return 20\n"


def _ask_orch(reply: str):
    """A minimal orchestrator whose engine returns the fixed reply."""
    o = Orchestrator.__new__(Orchestrator)
    o.resolution_engine = NS(
        raw_complete=lambda *a, **k: NS(
            text=reply, finish_reason="stop"),
        config=NS(max_tokens=2048))
    return o


def _unit(path="m.py"):
    return NS(language="python", path=path,
              current=NS(text=CUR), replayed=NS(text=REP))


def test_rr58_04_face1_torn_example_half_declines():
    """THE REPORT'S SHAPE: the merge body itself embeds a fenced
    example — the regex tears the merge at the inner fence and the
    longest fragment is the torn HEAD half (current-side lines +
    the docstring opener; `def second` from the replayed side
    silently gone). No replayed line binds in the fragment →
    decline (the torn half must not stage)."""
    head_half = (
        "def first():\n    return 1\n"
        + "DOC = ''' filler to make the torn head the longest fence\n"
        * 8)
    reply = (
        "```python\n" + head_half
        + "```text\nan inner example\n```\n"
        + "def second():\n    return 20\n```\n")
    out = _ask_orch(reply)._component_merge_ask(
        _unit(), "k", CUR, REP)
    assert out is None


def test_rr58_04_face3_longer_aside_declines():
    """An aside fence LONGER than the merge: the longest-fence
    selection takes the aside — no side lines bind, decline."""
    aside = "\n".join(f"# aside filler line {i}" for i in range(40))
    reply = (
        "```python\n" + MERGED + "\n```\n"
        f"For context:\n```text\n{aside}\n```")
    out = _ask_orch(reply)._component_merge_ask(
        _unit(), "k", CUR, REP)
    assert out is None


def test_rr58_04_honest_merge_binds_and_returns():
    """Control: a genuine merge carrying lines from both sides
    returns; the echo and truncation gates stay ahead of it."""
    reply = "```python\n" + MERGED + "\n```"
    out = _ask_orch(reply)._component_merge_ask(
        _unit(), "k", CUR, REP)
    assert out == MERGED.strip("\n")


def test_rr58_05_the_envelope_excludes_commentary_and_aside():
    """THE REPORT'S PROBED SHAPE: merge fence … prose … aside fence —
    the bound envelope selects the MERGE fence's body; the commentary
    never ships as the region."""
    reply = (
        "```python\n" + MERGED + "\n```\n"
        "Here is an example of the output format:\n"
        "```python\nprint('an aside example')\n```")
    env = _envelope_merge_fence(reply, _unit())
    assert env == MERGED
    assert "Here is an example" not in env
    assert "aside example" not in env


def test_rr58_05_the_embedded_example_rides_whole():
    """RR57-13's law preserved: a markdown merge whose example sits
    BETWEEN the both-arm lines rides whole (the earliest valid close
    spans across the inner pair)."""
    reply = (
        "```markdown\n"
        "# Title from current\n"
        "Example:\n"
        "```python\nprint('inner example')\n```\n"
        "Tail from replayed.\n"
        "```")
    env = _envelope_merge_fence(
        reply, NS(language="markdown", path="d.md",
                  current=NS(text="# Title from current\n"),
                  replayed=NS(text="Tail from replayed.\n")))
    assert "inner example" in env
    assert "Title from current" in env and "Tail from replayed." in env


def test_rr58_05_unbound_reply_returns_none():
    """No fence pair intersects both arms (a pure-aside reply): None —
    the caller declines with envelope_tried telemetry, never staging
    the unbound whole."""
    reply = ("```text\njust some commentary\n```\n"
             "```text\nmore commentary\n```")
    assert _envelope_merge_fence(reply, _unit()) is None
