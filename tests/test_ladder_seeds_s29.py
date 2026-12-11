"""S29-123 — the ladder seeds: the python rungs' apply arcs, driven.

The S29-115/116/117 lesson institutionalized: every rung gets a
gate-passing integration test through _whole_file_repair. This module
seeds the three python arcs the earlier passes left untested —
indblock (the side-carried indented block), the paren closer (the
stray-closer deletion), and the triple-quote closer — each with the
recorded fixture disciplines: span-exact candidate texts, the
echo-strip/side-candidate benches, and the rung's own flag.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.orchestrator import Orchestrator
from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    CandidateResolution,
)


class _FakeJournal:
    def __init__(self):
        self.events = []

    def emit(self, et, payload, **kw):
        self.events.append((et, payload))


def _unit(path="src/m.py", span=(0, 1)):
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="python",
        conflict_type="UU", unit_id=f"{path}:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="a\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="b\n"),
        original_worktree_text="a\n",
        marker_span=span,
    )


def _cand(text, cid):
    return CandidateResolution(
        candidate_id=cid, unit_id="u", model_name="deterministic",
        resolved_text=text, prompt_version="p", provenance="structural",
        self_reported_confidence=0.9, explanation="",
    )


def _orch(gate_accepts):
    orch = object.__new__(Orchestrator)
    orch.journal = _FakeJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )

    def _verify_file(*a, **k):
        ok = gate_accepts in (k.get("whole_text") or "")
        return SimpleNamespace(
            passed=ok,
            hard_failures=([SimpleNamespace(message="still broken")]
                           if not ok else []))

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    return orch


def _bench_ladder(monkeypatch, orch, sides):
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: (sides, ""))
    monkeypatch.setattr(orch, "_micro_stage_sides",
                        lambda path: (sides, ""))
    monkeypatch.setattr(
        Orchestrator, "_try_symbol_injection_repair",
        lambda self, *a, **k: None)
    monkeypatch.setattr(
        "capybase.orchestrator._try_gcc_fixit_repair", lambda *a, **k: None)
    monkeypatch.setattr(
        "capybase.orchestrator._whole_file_side_candidates", lambda u: [])
    monkeypatch.setattr(
        "capybase.orchestrator._try_boundary_echo_strip",
        lambda *a, **k: None)


def _rung_errors(journal, rung):
    return [p for et, p in journal.events
            if et == "repair_rung_error" and (p or {}).get("rung") == rung]


def test_indblock_restores_the_side_carried_block(monkeypatch):
    orch = _orch("        return 1")
    sides = {"current": "def fit(self):\n    if self.ready:\n"
                         "        return 1\n"}
    _bench_ladder(monkeypatch, orch, sides)
    buf = "def fit(self):\n    if self.ready:\n"
    accepted = [(_unit("src/m.py", (0, 1)),
                 _cand("def fit(self):\n    if self.ready:", "c0"))]
    fail = SimpleNamespace(
        message="src/m.py:2:5: IndentationError: expected an indented "
                "block after 'if' statement on line 2",
        validator="syntax")
    out = orch._whole_file_repair(
        "src/m.py", accepted, buf, [fail], deterministic_only=True)
    assert not _rung_errors(orch.journal, "indblock")
    assert out is not None and out[0][1].candidate_id.endswith(":indblock")
    assert "\n        return 1" in out[0][1].resolved_text


def test_indblock_takes_the_indented_side_occurrence(monkeypatch):
    # The side-scan matched ANY line whose stripped text equals the failed
    # statement — `(A and B) or A`, the indentation test could never
    # matter — so a module-level occurrence earlier in the side fed the
    # block collector and its body spliced in place of the indented one
    # this rung promises. The gate accepts only the indented occurrence's
    # block, so the hijacked scan declines and the arc is lost.
    orch = _orch("            return 1")
    sides = {"current":
             "else:\n        return 99\n"
             "def g():\n    if z:\n        else:\n"
             "            return 1\n"}
    _bench_ladder(monkeypatch, orch, sides)
    buf = ("def fit(self):\n    if self.ready:\n        return 1\n"
           "    else:\n")
    accepted = [(_unit("src/m.py", (0, 1)),
                 _cand(buf, "c0"))]
    fail = SimpleNamespace(
        message="src/m.py:4:5: IndentationError: expected an indented "
                "block after 'else' statement on line 4",
        validator="syntax")
    out = orch._whole_file_repair(
        "src/m.py", accepted, buf, [fail], deterministic_only=True)
    assert not _rung_errors(orch.journal, "indblock")
    assert out is not None and out[0][1].candidate_id.endswith(":indblock")
    assert "            return 1" in out[0][1].resolved_text
    assert "        return 99" not in out[0][1].resolved_text


def test_declined_rungs_mark_tried_for_the_unchanged_buffer(monkeypatch):
    # The C4 law: a rung that FIRED and was declined by the revalidation
    # is TRIED for this (failure-signature, buffer) and never re-runs on
    # the unchanged buffer. Three rungs skipped the marking their siblings
    # carry: det_echo and det_linker carried no tried key at all, and
    # storclass marked only on its success path — every internal decline
    # left it unmarked, so each round re-pays the rung's full work to the
    # same decline.
    orch = _orch(None)
    orch.verification.verify = lambda u, c: SimpleNamespace(
        passed=False,
        hard_failures=[SimpleNamespace(message="still broken")])
    _bench_ladder(monkeypatch, orch, {})
    calls = {"storclass": 0, "echo": 0, "linker": 0}

    def _find_misplaced(*a, **k):
        calls["storclass"] += 1
        return None

    def _echo(*a, **k):
        calls["echo"] += 1
        return ([(_unit(), _cand("def fit(self):\n    if self.ready:\n"
                                 "        return 1\n", "c1"))],
                {"variant": "left"})

    def _dedup(text, lang):
        calls["linker"] += 1
        return (text, 1)

    monkeypatch.setattr(
        "capybase.verification.find_misplaced_declaration", _find_misplaced)
    monkeypatch.setattr(
        "capybase.file_linker.deduplicate_imports", _dedup)
    monkeypatch.setattr(
        "capybase.orchestrator._try_boundary_echo_strip", _echo)
    buf = "def fit(self):\n    if self.ready:\n"
    accepted = [(_unit("src/m.py", (0, 1)), _cand(buf, "c0"))]
    fails = [
        SimpleNamespace(
            message="error: invalid storage class for function 'fit'",
            validator="build_test"),
        SimpleNamespace(
            message="src/m.py:1:1: error: duplicate import 'os'",
            validator="build_test"),
    ]
    out1 = orch._whole_file_repair(
        "src/m.py", accepted, buf, fails, deterministic_only=True)
    assert out1 is None
    out2 = orch._whole_file_repair(
        "src/m.py", accepted, buf, fails, deterministic_only=True)
    assert out2 is None
    assert calls == {"storclass": 1, "echo": 1, "linker": 1}


def test_paren_closer_deletes_the_stray_closer(monkeypatch):
    orch = _orch("return sum(xs)\n")
    _bench_ladder(monkeypatch, orch, {})
    buf = "def combine(xs):\n    return sum(xs))\n"
    accepted = [(_unit("src/m.py", (0, 1)),
                 _cand("def combine(xs):\n    return sum(xs))", "c0"))]
    fail = SimpleNamespace(
        message="src/m.py:2:20: SyntaxError: unmatched ')' (at line 2)",
        validator="syntax")
    out = orch._whole_file_repair(
        "src/m.py", accepted, buf, [fail], deterministic_only=True)
    assert not _rung_errors(orch.journal, "paren_closer")
    assert out is not None and out[0][1].candidate_id.endswith(":parenclose")
    assert "return sum(xs)\n" in out[0][1].resolved_text
    assert "xs))" not in out[0][1].resolved_text


def test_tripquote_closes_the_unterminated_literal(monkeypatch):
    # PRECEDENCE FINDING (recorded): the pystring-closer arm also lives
    # in the beam and shadows this rung on the same shape -- appending
    # the closer at END OF FILE, which compiles but folds the body's
    # tail INTO the closed literal (a duplicated, dead "return 1").
    # Benched here so the SURGICAL fix (closer at the opener line's
    # end) is what the ladder returns.
    monkeypatch.setattr(
        "capybase.orchestrator._try_deterministic_pystring_repair",
        lambda *a, **k: (None, "benched"))
    orch = _orch("'''Fit the model.'''")
    _bench_ladder(monkeypatch, orch, {})
    buf = "def fit(self):\n    '''Fit the model.\n    return 1\n"
    accepted = [(_unit("src/m.py", (0, 1)),
                 _cand("def fit(self):\n    '''Fit the model.\n"
                       "    return 1", "c0"))]
    # python reports the unterminated literal on the line AFTER the
    # opener; the fixer splices the closer at the opener line's end
    fail = SimpleNamespace(
        message="src/m.py:3:4: SyntaxError: unterminated triple-quoted "
                "string literal (detected at line 3)",
        validator="syntax")
    out = orch._whole_file_repair(
        "src/m.py", accepted, buf, [fail], deterministic_only=True)
    assert not _rung_errors(orch.journal, "tripquote")
    assert out is not None
    assert out[0][1].candidate_id.endswith(":tripquote")
    # the literal is closed: a second ''' exists downstream of the opener
    resolved = out[0][1].resolved_text
    assert resolved.count("'''") >= 2
    assert resolved.index("'''") < resolved.rindex("'''")


# NEVER pin repo=_ISOLATED_REPO: git operations then create /tmp/.git, which
# pollutes the host's SHARED tmp ancestry for unrelated tooling (the
# api-gateway credential-boundary incident). An isolated per-module
# temp dir serves the same purpose. Defined at the file tail — test
# functions resolve it at call time.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
