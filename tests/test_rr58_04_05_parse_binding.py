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
ORIGINAL_MARKED = ("pre();\n<<<<<<< H\ncur_body();\n=======\nrep_body();\n>>>>>>> b\npost();\n")


def _ask_orch(reply: str):
    """A minimal orchestrator whose engine returns the fixed reply. The
    ask journals each decline it makes."""
    o = Orchestrator.__new__(Orchestrator)
    o.journal = NS(emit=lambda *a, **k: None)
    o.step = 1
    o.resolution_engine = NS(
        raw_complete=lambda *a, **k: NS(
            text=reply, finish_reason="stop"),
        config=NS(max_tokens=2048))
    return o


def _unit(path="m.py"):
    # unit_id: the ask stores its round under the unit's id
    return NS(language="python", path=path, unit_id=f"{path}:1:0",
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


def test_a_four_tick_opener_is_not_closed_by_the_examples_three_ticks():
    """The envelope paired fence lines with no closability test. A reply
    whose outer fence is a four-tick run around a three-tick example bound
    the opener to the example's own lines — both sit among the fence lines
    — and returned a fragment that ended inside the example: the closing
    fence and the replayed lines after it were lost, and a raw fence line
    shipped in the region. The shared iterator had read the reply
    correctly, closed and whole; the tear guard, counting the example's
    inner fence lines, handed it to the envelope."""
    reply = (
        "````markdown\n"
        "# Title from current\n"
        "Example:\n"
        "```bash\n"
        "pip install capybase==2.0\n"
        "```\n"
        "Tail from replayed.\n"
        "````")
    env = _envelope_merge_fence(
        reply, NS(language="markdown", path="d.md",
                  current=NS(text="# Title from current\n"),
                  replayed=NS(text="pip install capybase==2.0\n"
                                  "Tail from replayed.\n")))
    assert env == (
        "# Title from current\n"
        "Example:\n"
        "```bash\n"
        "pip install capybase==2.0\n"
        "```\n"
        "Tail from replayed.")


def test_rr58_05_unbound_reply_returns_none():
    """No fence pair intersects both arms (a pure-aside reply): None —
    the caller declines with envelope_tried telemetry, never staging
    the unbound whole."""
    reply = ("```text\njust some commentary\n```\n"
             "```text\nmore commentary\n```")
    assert _envelope_merge_fence(reply, _unit()) is None


def test_rr58_27_truncated_reply_declines_before_the_parse():
    """RR58-27's symmetry leg: the merge route declines a truncated
    reply BEFORE the fence parse (the same one-line law
    _component_merge_ask has carried since RR57-40) — the named
    truncated_reply decline, nothing staged."""
    import capybase.orchestrator as orch_mod
    from capybase.orchestrator import Orchestrator
    events: list = []
    o = Orchestrator.__new__(Orchestrator)
    o.journal = NS(emit=lambda n, p, **k: events.append((n, p)))
    o.step = 1
    o.resolution_engine = NS(
        raw_complete=lambda *a, **k: NS(
            text="```python\nhalf of a merge", finish_reason="length"),
        config=NS(max_tokens=2048, context_window=8192,
                  completion_reserve=2048))
    o.config = NS(
        features=NS(side_collapse_merge_route=True),
        future=NS(enable_series_choice_points=False))
    o._current_replay_item = lambda: None
    o.verification = NS(verify_file=lambda *a, **k: NS(
        passed=True, hard_failures=[], resolved_text=None))
    o.git = NS(repo="/r", write_worktree_file=lambda *a: None)
    unit = NS(
        session_id="s", step_index=1, path="m.py", language="python",
        unit_id="m.py:1:0", marker_span=(0, 3),
        base=NS(text=""), current=NS(text=CUR), replayed=NS(text=REP),
        original_worktree_text=ORIGINAL_MARKED)
    out = o._both_rewrite_model_merge(
        "m.py", "python", "base", {"current": CUR, "replayed": REP},
        "buffer", "replayed",
        {"choice": "neither", "confidence": 0.95, "reason": "weave"},
        [(unit, NS(resolved_text="buffer", provenance="plain_llm"))],
        ORIGINAL_MARKED)
    assert out is None
    decls = [p for n, p in events
             if n == "side_collapse_merge_declined"]
    assert decls and decls[0]["reason"] == "truncated_reply"


def test_rr58_34_condition_group_head_is_the_callee():
    """RR58-34's probe (mining's _head): `if (a <= b) foo(x)` — the
    head is the CALLEE (foo), never the condition word; two DIFFERENT
    callees migrating under the same condition shape stay TWO rules
    (the parent's any-<-or-( freeze headed both groups to "if" and
    merged them into one condition-keyed group); operator '<='
    never opens."""
    from capybase.experience import (
        PROVENANCE_DETERMINISTIC_PROVEN, RepairExperience)
    from capybase.mining import mine_patterns

    def rec(old, new):
        return RepairExperience(
            provenance=PROVENANCE_DETERMINISTIC_PROVEN,
            problem_keys=("D0:a.py:x",), problem_evidence=(),
            plan_id="p", plan_origin="deterministic",
            mechanisms=("typed_REPLACE_REGION",),
            files=("a.py",), rewrites=((old, new),), rounds=1)

    rules = mine_patterns(
        [rec(f"if (a <= {v}) foo(x);", f"if (a <= {v}) bar(x);")
         for v in ("1", "2", "3")]
        + [rec(f"if (a <= {v}) baz(y);", f"if (a <= {v}) qux(y);")
           for v in ("4", "5", "6")],
        min_support=3)
    # two rules — one per callee, never one merged under "if"
    assert len(rules) == 2
    texts = " ".join(r.pattern_old for r in rules)
    assert "foo" in texts and "baz" in texts


def test_rr60_02_ternary_tail_heads_the_value_arm_callee():
    """RR60-02's probe (the wave-13 rewrite's residue): the python
    conditional-expression spelling — `foo(x) if c else bar(y)` heads
    the VALUE ARM's callee (foo), never the tail's last callee: two
    DIFFERENT callees under a shared ternary tail stay TWO rules
    (the parent walked past the arm and landed bar for both,
    coalescing them — the same-API-migration disease on the ternary
    spelling)."""
    from capybase.experience import (
        PROVENANCE_DETERMINISTIC_PROVEN, RepairExperience)
    from capybase.mining import mine_patterns

    def rec(old, new):
        return RepairExperience(
            provenance=PROVENANCE_DETERMINISTIC_PROVEN,
            problem_keys=("D0:a.py:x",), problem_evidence=(),
            plan_id="p", plan_origin="deterministic",
            mechanisms=("typed_REPLACE_REGION",),
            files=("a.py",), rewrites=((old, new),), rounds=1)

    rules = mine_patterns(
        [rec(f"r = foo({v}) if fast else bar(y);",
             f"r = foo2({v}) if fast else bar(y);")
         for v in ("1", "2", "3")]
        + [rec(f"r = qux({v}) if fast else bar(y);",
               f"r = qux2({v}) if fast else bar(y);")
           for v in ("4", "5", "6")],
        min_support=3)
    # two rules — one per value-arm callee, never one merged under
    # the shared ternary tail's last callee
    assert len(rules) == 2
    texts = " ".join(r.pattern_old for r in rules)
    assert "foo" in texts and "qux" in texts
