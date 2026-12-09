"""S29-112 — the rename rung's None-guard (the dead-on-arrival fix).

The s28 harvest carries 125 repair_rung_error{rung: rename} events, all
`TypeError: decoding to str: need a bytes-like object, NoneType found`:
on python 3.14, re.escape(None) raises exactly that, and the rung's
line-search escaped the symbol BEFORE the None-guard — so every round
whose failures name no absent member (the common round) crashed the
rung inside its best-effort wrapper. The fix derives the symbol first,
declines WITH TELEMETRY when absent (parity with the tree-absent
trigger), falls back to the accumulated failures (S28-275(a) parity),
and only then builds the escape.
"""

from __future__ import annotations

from types import SimpleNamespace

from capybase.orchestrator import (
    Orchestrator,
    _failures_name_compiler_absent_member,
)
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


def _unit(path="src/x.cpp", span=(0, 2)):
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language="cpp",
        conflict_type="UU", unit_id=f"{path}:1:0",
        unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="a;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="b;\n"),
        original_worktree_text="a;\n",
        marker_span=span,
    )


def _cand(text, cid):
    return CandidateResolution(
        candidate_id=cid, unit_id="u", model_name="deterministic",
        resolved_text=text, prompt_version="p", provenance="structural",
        self_reported_confidence=0.9, explanation="",
    )


_HINT_FAIL = SimpleNamespace(
    message="src/x.cpp:2:26: error: 'struct S' has no member named "
            "'abcd'; did you mean 'abc'?  [-Wpermissive]",
    validator="c_builds")

_NO_MEMBER_FAIL = SimpleNamespace(
    message="/w/src/x.cpp:12:3: error: 'class X' has no member 'q'",
    validator="c_builds")


def test_derivation_returns_none_without_a_member_shape():
    sym, hint = _failures_name_compiler_absent_member([_NO_MEMBER_FAIL])
    assert sym is None and hint is None


def test_derivation_returns_symbol_and_hint():
    sym, hint = _failures_name_compiler_absent_member([_HINT_FAIL])
    assert sym == "abcd" and hint == "abc"


def test_rung_declines_with_telemetry_when_no_member_named(monkeypatch):
    """THE 125-event crash shape, driven end-to-end through
    _whole_file_repair: the failures name no absent member (the
    tree-absent trigger declined the same round, per duckdb-0020's
    trace) — the rung must JOURNAL the decline and never raise through
    the wrapper, i.e. re.escape never sees the None symbol."""
    orch = object.__new__(Orchestrator)
    orch.journal = _FakeJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )

    def _verify_file(*a, **k):
        return SimpleNamespace(passed=True, hard_failures=[])

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: ({"current": "int q();\n"}, ""))
    monkeypatch.setattr(
        orch, "_micro_stage_sides",
        lambda path: ({"current": "int q();\n"}, ""))
    accepted = [(_unit(), _cand("int main() {\n  return q();\n}\n", "c0"))]
    orch._whole_file_repair(
        "src/x.cpp", accepted, "int main() {\n  return q();\n}\n",
        [_NO_MEMBER_FAIL], deterministic_only=True)
    kinds = [e[0] for e in orch.journal.events]
    # the pin is the RENAME rung: later rungs may error on the partial
    # fixture (the side_pick rung wants full orchestrator state) — the
    # contract is that no error names rung rename.
    rename_errors = [p for et, p in orch.journal.events
                     if et == "repair_rung_error"
                     and (p or {}).get("rung") == "rename"]
    assert not rename_errors
    assert kinds.count("rename_rung_declined") == 1
    declined = [p for et, p in orch.journal.events
                if et == "rename_rung_declined"][0]
    assert declined["reason"] == "no_compiler_absent_member"


def test_rung_declines_no_rename_hint_shape(monkeypatch):
    """Review fix: the trigger's OTHER decline — the failures name an
    absent member but gcc offers no `did you mean` hint — was silent
    (the apply guard's _rn_hint term); it now journals the decline so
    the census sees the engagement."""
    orch = object.__new__(Orchestrator)
    orch.journal = _FakeJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )

    def _verify_file(*a, **k):
        return SimpleNamespace(passed=True, hard_failures=[])

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: ({"current": ""}, ""))
    monkeypatch.setattr(
        orch, "_micro_stage_sides", lambda path: ({}, ""))
    accepted = [(_unit(), _cand("int main() {\n  return q();\n}\n", "c0"))]
    no_hint = SimpleNamespace(
        message="src/x.cpp:2:22: error: 'class X' has no member named 'abcd'",
        validator="c_builds")
    orch._whole_file_repair(
        "src/x.cpp", accepted, "int main() {\n  return q();\n}\n",
        [no_hint], deterministic_only=True)
    rename_errors = [p for et, p in orch.journal.events
                     if et == "repair_rung_error"
                     and (p or {}).get("rung") == "rename"]
    assert not rename_errors
    declined = [p for et, p in orch.journal.events
                if et == "rename_rung_declined"]
    assert len(declined) == 1
    assert declined[0]["reason"] == "no_rename_hint"
    assert declined[0]["symbol"] == "abcd"


def test_a_trigger_decline_leaves_the_rung_armed_for_the_later_union(
        monkeypatch):
    """The tried key is claimed when the trigger ENGAGES, not at entry
    (the tree-absent rung's rule): the accumulated union is an input the
    (signature, buffer) key does not carry, so a round whose trigger saw
    no member must not consume the rung for a later round whose
    accumulated union names one — the same failures on the same buffer
    come back (an answer put back by the restoration door) and the rung
    must re-evaluate instead of sitting silently skipped."""
    orch = object.__new__(Orchestrator)
    orch.journal = _FakeJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )

    def _verify_file(*a, **k):
        return SimpleNamespace(passed=False, hard_failures=[])

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: ({"current": ""}, ""))
    monkeypatch.setattr(
        orch, "_micro_stage_sides", lambda path: ({}, ""))
    accepted = [(_unit(), _cand("int main() {\n  return q();\n}\n", "c0"))]
    buf = "int main() {\n  return q();\n}\n"
    plain = SimpleNamespace(
        message="src/x.cpp:2:12: error: lvalue required as increment operand",
        validator="c_builds")

    # Round 1: no absent member anywhere — the trigger declines by name.
    orch._whole_file_repair(
        "src/x.cpp", accepted, buf, [plain], deterministic_only=True)
    first = [p for et, p in orch.journal.events
             if et == "rename_rung_declined"]
    assert [p["reason"] for p in first] == ["no_compiler_absent_member"]

    # Round 2: the SAME failures on the SAME buffer — the key's inputs
    # are unchanged — but the accumulated union now names the member.
    # The rung re-evaluates, engages, and its no-hint half declines by
    # name. A key claimed at entry left this round silently rung-less.
    union = SimpleNamespace(
        message="src/x.cpp:2:22: error: 'class X' has no member named 'abcd'",
        validator="c_builds")
    orch._whole_file_repair(
        "src/x.cpp", accepted, buf, [plain],
        deterministic_only=True, accumulated_failures=[union])
    second = [p for et, p in orch.journal.events
              if et == "rename_rung_declined"]
    assert any(p["reason"] == "no_rename_hint"
               and p.get("symbol") == "abcd" for p in second), (
        "the accumulated union must re-arm the rung its trigger decline "
        "left armed")


def test_exptok_variant_loop_prev_line_tail_wins_end_to_end(monkeypatch):
    """S29-113's loop driven through _whole_file_repair: the ladder
    reaches exptok (tree-absent and rename both decline on the
    memberless expected-token failure), the reported-pos insert fails
    the gate, the prev-line-tail insert passes, and the rung returns
    its candidate with the variant named on both events."""
    orch = object.__new__(Orchestrator)
    orch.journal = _FakeJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )

    buf = "struct S {\n\tint abc;\n}\nint f(S s) { return s.abc; }\n"

    def _verify_file(*a, **k):
        whole = k.get("whole_text") or ""
        ok = "};" in whole
        return SimpleNamespace(
            passed=ok,
            hard_failures=([SimpleNamespace(message="still broken")]
                           if not ok else []))

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: ({"current": ""}, ""))
    monkeypatch.setattr(
        orch, "_micro_stage_sides", lambda path: ({}, ""))
    accepted = [(_unit("src/x.cpp", (0, 1)),
                 # no trailing newline: the splice replaces lines 0-1 verbatim
                 _cand("struct S {\n\tint abc;", "c0"))]
    fail = SimpleNamespace(
        message="src/x.cpp:4:1: error: expected "
                "\u2018;\u2019 after struct definition",
        validator="c_builds")
    out = orch._whole_file_repair(
        "src/x.cpp", accepted, buf, [fail], deterministic_only=True)
    rename_errors = [p for et, p in orch.journal.events
                     if et == "repair_rung_error"
                     and (p or {}).get("rung") in ("rename", "expected_token")]
    assert not rename_errors
    declined = [p for et, p in orch.journal.events
                if et == "exptok_declined"]
    assert [d["variant"] for d in declined] == ["reported_pos"]
    applied = [p for et, p in orch.journal.events
               if et == "expected_token_applied"]
    assert len(applied) == 1 and applied[0]["variant"] == "prev_line_tail"
    assert applied[0]["line"] == 3  # the struct's closing brace line
    assert out is not None and out[0][1].candidate_id.endswith(":exptok")
    assert "\n};" in out[0][1].resolved_text


def test_rename_apply_path_returns_candidate_end_to_end(monkeypatch):
    """The redis-0032 shape through the full ladder: the hint names a
    distinct symbol present in the sides, the splice swaps it at the
    error line, the gate passes — the rung RETURNS its candidate (the
    apply path S29-115 proved had never once executed)."""
    orch = object.__new__(Orchestrator)
    orch.journal = _FakeJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )
    buf = "struct S { int abc; };\nint f(S s) { return s.abcd; }\n"

    def _verify_file(*a, **k):
        whole = k.get("whole_text") or ""
        ok = "s.abcxyz;" in whole
        return SimpleNamespace(
            passed=ok,
            hard_failures=([SimpleNamespace(message="still broken")]
                           if not ok else []))

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    # the hint-bearing side: gcc's `did you mean 'abcxyz'` must exist in
    # the tree (a side or the original) for the hint-in-tree guard
    hint_side = "struct S { int abc; };\nint abcxyz;\n"
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: ({"current": hint_side}, ""))
    monkeypatch.setattr(
        orch, "_micro_stage_sides",
        lambda path: ({"current": hint_side}, ""))
    monkeypatch.setattr(
        Orchestrator, "_try_symbol_injection_repair",
        lambda self, *a, **k: None)
    monkeypatch.setattr(
        "capybase.orchestrator._try_gcc_fixit_repair", lambda *a, **k: None)
    monkeypatch.setattr(
        "capybase.orchestrator._whole_file_side_candidates",
        lambda units: [])
    accepted = [(_unit("src/x.cpp", (0, 1)),
                 _cand("struct S { int abc; };\nint f(S s) "
                       "{ return s.abcd; }", "c0"))]
    fail = SimpleNamespace(
        message="src/x.cpp:2:26: error: 'struct S' has no member named "
                "'abcd'; did you mean 'abcxyz'?",
        validator="c_builds")
    out = orch._whole_file_repair(
        "src/x.cpp", accepted, buf, [fail], deterministic_only=True)
    rename_errors = [p for et, p in orch.journal.events
                     if et == "repair_rung_error"
                     and (p or {}).get("rung") == "rename"]
    assert not rename_errors
    applied = [p for et, p in orch.journal.events
               if et == "rename_rung_applied"]
    assert len(applied) == 1
    assert applied[0]["symbol"] == "abcd" and applied[0]["hint"] == "abcxyz"
    assert applied[0]["trigger_source"] == "current"
    assert out is not None and out[0][1].candidate_id.endswith(":rename")
    assert "return s.abcxyz;" in out[0][1].resolved_text


def test_exptok_walk_error_converges_in_round(monkeypatch):
    """S29-120: the 0063 cascade in miniature — the first insert's gate
    names the NEXT missing token (the walked error); the rung re-parses
    its own gate output, enqueues the fresh plan, and converges IN one
    round instead of one round per step."""
    orch = object.__new__(Orchestrator)
    orch.journal = _FakeJournal()
    orch.step = 1
    orch.git = SimpleNamespace(repo=_ISOLATED_REPO)
    orch.config = SimpleNamespace(
        future=SimpleNamespace(),
        policy=SimpleNamespace(max_whole_file_repair_seconds=1),
    )
    buf = ("struct A {\n\tint a;\n}\nstruct B {\n\tint b;\n}\n")

    def _verify_file(*a, **k):
        whole = k.get("whole_text") or ""
        if ";;" in whole:
            return SimpleNamespace(passed=True, hard_failures=[])
        return SimpleNamespace(
            passed=False,
            hard_failures=[SimpleNamespace(
                message="src/x.cpp:6:1: error: expected "
                        "\u2018;\u2019 after struct definition",
                validator="c_builds")])

    orch.verification = SimpleNamespace(verify_file=_verify_file)
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: ({"current": ""}, ""))
    monkeypatch.setattr(
        orch, "_micro_stage_sides", lambda path: ({}, ""))
    accepted = [(_unit("src/x.cpp", (0, 1)),
                 _cand("struct A {\n\tint a;\n}\nstruct B {\n\tint b;\n}",
                       "c0"))]
    fail = SimpleNamespace(
        message="src/x.cpp:4:1: error: expected "
                "\u2018;\u2019 after struct definition",
        validator="c_builds")
    out = orch._whole_file_repair(
        "src/x.cpp", accepted, buf, [fail], deterministic_only=True)
    rename_errors = [p for et, p in orch.journal.events
                     if et == "repair_rung_error"
                     and (p or {}).get("rung") == "expected_token"]
    assert not rename_errors
    declined = [p for et, p in orch.journal.events
                if et == "exptok_declined"]
    assert len(declined) >= 2  # the walked plan ran in the SAME round
    applied = [p for et, p in orch.journal.events
               if et == "expected_token_applied"]
    assert len(applied) == 1
    assert out is not None and out[0][1].candidate_id.endswith(":exptok")
    assert "\tint b;;" in out[0][1].resolved_text


# NEVER pin repo=_ISOLATED_REPO: git operations then create /tmp/.git, which
# pollutes the host's SHARED tmp ancestry for unrelated tooling (the
# api-gateway credential-boundary incident). An isolated per-module
# temp dir serves the same purpose. Defined at the file tail — test
# functions resolve it at call time.
import tempfile as _tmpfile_mod
_ISOLATED_REPO = _tmpfile_mod.mkdtemp(prefix="capybase-test-")
