"""S30-156a/156b — the side-consistency rung's honesty and the scoring
build's freshness.

156a (duckdb-0143's anatomy): the rung classified "novel" lines against
the conflict FRAGMENT sides while repairing the WHOLE-FILE buffer — on
an 800-line file with 3-line fragments nearly every line read as
novel, so the delete action removed arbitrary legitimate statements,
and the call site journaled ``passed: true`` without verifying. The
pins here hold the four corrections in place:

- the FILE-LEVEL sides (``file_sides``) make "novel" mean invented —
  a legitimate merge line is never deleted, an invented one still is;
- the common-line restore never lands beside its own twin;
- the call site VERIFIES: a garbage repair is declined with the TRUE
  ``passed: false`` journaled, a compiling repair is adopted;
- dup_eradication extracts gcc 15's Unicode-quoted names (the 0143
  diagnostic) instead of declining with ``no_name_in_diagnostic``.

156b (the scoring-build mtime false-pass): ``_touch_session_written``
freshens exactly the session-written sources before the runner build.
"""

from __future__ import annotations

from types import SimpleNamespace

import capybase.orchestrator as orch_mod
from capybase.conflict_model import ConflictSide, ConflictUnit
from capybase.orchestrator import (
    Orchestrator,
    _try_duplicate_eradication_repair,
    _try_side_consistency_repair,
)


class _RecJournal:
    def __init__(self):
        self.events: list[tuple[str, dict]] = []

    def emit(self, event, payload, **_kw):
        self.events.append((event, payload))


def _wf_unit(uid="u0"):
    """A whole-file unit whose FRAGMENTS are tiny (the 0143 shape: the
    conflict block is 3 lines; the buffer is the whole file)."""
    return ConflictUnit(
        session_id="s", step_index=0, path="src/big.cpp", language="cpp",
        conflict_type="UU", unit_id=uid, unit_kind="whole_file",
        base=ConflictSide(label="BASE", text="int keep_base;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="int keep_cur;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="int keep_rep;\n"),
        original_worktree_text="", marker_span=None,
    )


def _cand(text, cid="u0:llm"):
    return SimpleNamespace(resolved_text=text, candidate_id=cid,
                           model_name="m", provenance="plain_llm")


def _big_buffer(n=60):
    """n one-liner functions — every line balanced, no blank lines."""
    return "".join(f"int f{i}() {{ return {i}; }}\n" for i in range(n))


# ---------------------------------------------------------------------------
# (a) the file-level side sets
# ---------------------------------------------------------------------------

def test_file_level_sides_protect_legitimate_merge_lines():
    """The 0143 defect: every buffer line is outside the fragments, so
    the OLD rung deleted a random legitimate statement beside the
    error. Under the FILE-LEVEL sides (which cover strictly more lines)
    the same lines are side lines — Action 2 declines, nothing ships."""
    buffer = _big_buffer()
    accepted = [(_wf_unit(), _cand(buffer))]
    # the file-level sides: the merge kept every buffer line
    file_sides = ({"current": buffer, "replayed": buffer}, buffer)
    failures = [SimpleNamespace(
        message="src/big.cpp:40:5: error: expected ';' before 'return'")]
    out = _try_side_consistency_repair(
        failures, buffer, accepted, 0, file_sides=file_sides)
    assert out is None  # nothing in the window is invented — decline


def test_invented_line_still_deletes_under_file_sides():
    """The rung's real job survives the correction: a line in NO side
    (base/current/replayed at file level AND fragments) still deletes.
    The invented line is ADDED beside the merge (not replacing a common
    line) so the common-restore action has nothing to say first."""
    big = _big_buffer()
    lines = big.split("\n")
    lines.insert(39, "int totally_invented_by_model_zzz();")
    buffer = "\n".join(lines)
    accepted = [(_wf_unit(), _cand(buffer))]
    file_sides = ({"current": big, "replayed": big}, big)
    failures = [SimpleNamespace(
        message="src/big.cpp:40:5: error: expected ';' before 'return'")]
    out = _try_side_consistency_repair(
        failures, buffer, accepted, 0, file_sides=file_sides)
    assert out is not None
    repaired = out[0][1].resolved_text
    assert "totally_invented_by_model_zzz" not in repaired
    assert "int f39() { return 39; }" in repaired  # the neighbors intact


def test_fragment_sides_still_used_when_stages_cover_less():
    """No stages available (file_sides=None): the fragments drive the
    classification exactly as before — the window's first
    outside-fragment line is novel and deletes (the legacy fallback
    classification, pinned as-is)."""
    buffer = _big_buffer()
    accepted = [(_wf_unit(), _cand(buffer))]
    failures = [SimpleNamespace(
        message="src/big.cpp:40:5: error: expected ';' before 'return'")]
    out = _try_side_consistency_repair(failures, buffer, accepted, 0)
    assert out is not None
    repaired = out[0][1].resolved_text
    # the error targets line 40; the first novel line in the ±3 window
    # is f36 (the fragments cover only the keep_* lines)
    assert "int f36() { return 36; }" not in repaired
    assert repaired.count("\n") == buffer.count("\n") - 1


# ---------------------------------------------------------------------------
# (b) the common-line restore never duplicates its twin
# ---------------------------------------------------------------------------

def _restore_unit():
    """Fragments whose common line is an assignment the buffer may
    already carry a variant of; the window lines (head/mid/fillers)
    are side lines so the delete action has nothing to say."""
    fillers = "".join(f"int filler{i}();\n" for i in range(7))
    return ConflictUnit(
        session_id="s", step_index=0, path="src/r.cpp", language="cpp",
        conflict_type="UU", unit_id="r0", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text="int x = 1;\n" + fillers),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="int x = 3;\nint head();\nint mid();\n"
                                  + fillers + "int tail();\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="int x = 3;\nint head();\nint mid();\n"
                                   + fillers + "int tail();\n"),
        original_worktree_text="", marker_span=None,
    )


_RESTORE_FAILURES = [SimpleNamespace(
    message="src/r.cpp:2:1: error: expected expression")]


def test_restore_skips_when_a_stripped_twin_already_sits_in_the_buffer():
    """The dropped common line's whitespace-insensitive twin is already
    in the buffer (far from the error window) — restoring would
    duplicate it. The rung declines."""
    fillers = "".join(f"int filler{i}();\n" for i in range(7))
    # the exact line "int x = 3;" is absent, but its twin is present
    buffer = ("int head();\nint mid();\n" + fillers
              + "  int x = 3;  \nint tail();\n")
    accepted = [(_restore_unit(), _cand(buffer))]
    out = _try_side_consistency_repair(
        _RESTORE_FAILURES, buffer, accepted, 0)
    assert out is None


def test_restore_skips_a_modified_variant_of_a_base_assignment():
    """0143's insertion shape: the buffer carries a DIFFERENT value for
    the same base variable — the common line is a stale variant, and
    restoring it would assign the variable twice."""
    fillers = "".join(f"int filler{i}();\n" for i in range(7))
    buffer = ("int head();\nint mid();\n" + fillers
              + "int x = 2;\nint tail();\n")
    accepted = [(_restore_unit(), _cand(buffer))]
    out = _try_side_consistency_repair(
        _RESTORE_FAILURES, buffer, accepted, 0)
    assert out is None
    # and the clean case still restores: no twin, no variant — the
    # agreed line comes back exactly once
    buffer2 = "int head();\nint mid();\n" + fillers + "int tail();\n"
    accepted2 = [(_restore_unit(), _cand(buffer2))]
    out2 = _try_side_consistency_repair(
        _RESTORE_FAILURES, buffer2, accepted2, 0)
    assert out2 is not None
    assert out2[0][1].resolved_text.count("int x = 3;") == 1


# ---------------------------------------------------------------------------
# (c) the call-site verification (the real gate)
# ---------------------------------------------------------------------------

class _NS:
    """Config namespace: unset flags read False (un-armed defaults)."""

    def __init__(self, **kw):
        object.__setattr__(self, "_kw", kw)

    def __getattr__(self, name):
        try:
            return self._kw[name]
        except KeyError:
            return False


def _gate_orch(tmp_path, *, gate_passed):
    orch = object.__new__(Orchestrator)
    orch.journal = _RecJournal()
    orch.step = 1
    repo = tmp_path / "r"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "f.cpp").write_text("int a() { return 1; }\n")
    from tests.test_micro_cegis import _FakeGit
    orch.git = _FakeGit(repo, {})
    calls: list[dict] = []

    def _gate(path, language, original, spans, **kw):
        calls.append({"path": path, "language": language,
                      "spans": list(spans)})
        return SimpleNamespace(passed=gate_passed, hard_failures=[])

    orch.verification = SimpleNamespace(verify_file=_gate)
    orch.config = _NS(policy=_NS(max_whole_file_repair_seconds=0),
                      future=_NS())
    orch._write_worktree_only = lambda *a, **k: None
    return orch, calls


def _decline_earlier_rungs(monkeypatch):
    """Isolate the side-consistency rung: the earlier deterministic
    rungs and the follow-on consensus rung decline (they are pinned in
    their own files); _true_stage_sides yields no stages so the
    fragment classification drives the repair."""
    monkeypatch.setattr(orch_mod, "_try_gcc_fixit_repair",
                        lambda *a, **k: None)
    monkeypatch.setattr(orch_mod, "_try_duplicate_eradication_repair",
                        lambda *a, **k: None)
    monkeypatch.setattr(orch_mod, "_try_deterministic_cc_repair",
                        lambda *a, **k: None)
    monkeypatch.setattr(orch_mod, "_try_side_consensus_repair",
                        lambda *a, **k: None)
    monkeypatch.setattr(orch_mod, "_true_stage_sides",
                        lambda git, path: None)


_SC_BUFFER = ("int a() { return 1; }\n"
              "int totally_invented_by_model_zzz();\n"
              "int b() { return 2; }\n"
              "int c() { return 3; }\n")
_SC_SIDES = ("int a() { return 1; }\nint b() { return 2; }\n"
             "int c() { return 3; }\n")


def _sc_accepted():
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/f.cpp", language="cpp",
        conflict_type="UU", unit_id="u0", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=_SC_SIDES),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=_SC_SIDES),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=_SC_SIDES),
        original_worktree_text=_SC_SIDES, marker_span=None)
    return [(unit, _cand(_SC_BUFFER, cid="u0:llm"))]


def _sc_failures():
    return [SimpleNamespace(
        message="src/f.cpp:2:30: error: use of undeclared identifier "
                "'totally_invented_by_model_zzz'")]


def test_call_site_journals_true_verdict_and_declines_garbage(tmp_path,
                                                              monkeypatch):
    """The 0143 shipping defect: the site journaled passed:true without
    verifying. Now the TRUE verdict lands in the journal and a
    non-compiling repair is declined (the method falls through)."""
    _decline_earlier_rungs(monkeypatch)
    orch, gate_calls = _gate_orch(tmp_path, gate_passed=False)
    out = orch._whole_file_repair(
        "src/f.cpp", _sc_accepted(), _SC_SIDES, _sc_failures(),
        deterministic_only=True)
    # the gate ran on the REPAIRED spans (the invented line's unit
    # substituted), and its verdict was journaled verbatim
    assert gate_calls, "the call site must verify the sidefix"
    verdicts = [p for e, p in orch.journal.events
                if e == "candidate_validated"
                and p.get("deterministic_side_consistency_repair")]
    assert verdicts and verdicts[0]["passed"] is False
    # declined: the return carries no :sidefix candidate
    if out:
        assert all(":sidefix" not in (getattr(c, "candidate_id", "") or "")
                   for _u, c in out)


def test_call_site_adopts_a_compiling_repair(tmp_path, monkeypatch):
    """The mirror: when the spliced repair passes verify_file it ships,
    exactly like the alternation-collapse sibling."""
    _decline_earlier_rungs(monkeypatch)
    orch, gate_calls = _gate_orch(tmp_path, gate_passed=True)
    out = orch._whole_file_repair(
        "src/f.cpp", _sc_accepted(), _SC_SIDES, _sc_failures(),
        deterministic_only=True)
    assert out is not None
    assert any(":sidefix" in (getattr(c, "candidate_id", "") or "")
               for _u, c in out)
    verdicts = [p for e, p in orch.journal.events
                if e == "candidate_validated"
                and p.get("deterministic_side_consistency_repair")]
    assert verdicts and verdicts[0]["passed"] is True
    # the adopted buffer is the repair (the invented line gone)
    assert "totally_invented_by_model_zzz" not in out[0][1].resolved_text


# ---------------------------------------------------------------------------
# (d) the Unicode-quoted diagnostic names (dup_eradication's enabler)
# ---------------------------------------------------------------------------

_DUP_BUFFER = (
    "class duckdb::KeywordMatcher {\n"
    "public:\n"
    "    bool Matches(const string &s);\n"
    "};\n"
    "int pad() { return 1; }\n"
    "class duckdb::KeywordMatcher {\n"
    "public:\n"
    "    bool Matches(const string &s);\n"
    "};\n")

_GCC15_MSG = ("src/matcher.cpp:90:21: error: redefinition of "
              "\u2018class duckdb::KeywordMatcher\u2019")


def test_unicode_quoted_redefinition_name_engages_dup_eradication():
    """gcc 15 quotes the entity with curly quotes; the ASCII-only
    pattern declined with no_name_in_diagnostic on both 0143 flights
    and the duplicate-specific rung never ran."""
    declines: list[dict] = []
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/matcher.cpp",
        language="cpp", conflict_type="UU", unit_id="d0",
        unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=_DUP_BUFFER),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=_DUP_BUFFER),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=_DUP_BUFFER),
        original_worktree_text=_DUP_BUFFER, marker_span=None)
    accepted = [(unit, _cand(_DUP_BUFFER, cid="d0:llm"))]
    out = _try_duplicate_eradication_repair(
        [SimpleNamespace(message=_GCC15_MSG)], _DUP_BUFFER, accepted, 0,
        journal=lambda name, payload: declines.append(payload))
    assert out is not None, f"rung declined: {declines}"
    repaired = out[0][1].resolved_text
    assert repaired.count("class duckdb::KeywordMatcher") == 1
    assert "int pad() { return 1; }" in repaired  # the rest intact


def test_qualified_diagnostic_name_matches_unqualified_namespace_defs():
    """The 0143 re-run's completion: gcc names ‘class
    duckdb::KeywordMatcher’ but the buffer defines `class
    KeywordMatcher` inside `namespace duckdb` — the qualified search
    returns region_count_0. The unqualified-tail retry finds the two
    regions and the rung engages. The buffer is a synthetic stand-in:
    only the names the diagnostic reports are the corpus's; the class
    bodies are invented."""
    buf = (
        "namespace duckdb {\n"
        "class KeywordMatcher {\n"
        "    bool accept(const char *word);\n"
        "};\n"
        "int pad() { return 1; }\n"
        "class KeywordMatcher {\n"
        "    bool accept(const char *word);\n"
        "};\n"
        "} // namespace duckdb\n")
    declines: list[dict] = []
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/matcher.cpp",
        language="cpp", conflict_type="UU", unit_id="d1",
        unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=buf),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=buf),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=buf),
        original_worktree_text=buf, marker_span=None)
    accepted = [(unit, _cand(buf, cid="d1:llm"))]
    out = _try_duplicate_eradication_repair(
        [SimpleNamespace(message=_GCC15_MSG)], buf, accepted, 0,
        journal=lambda name, payload: declines.append(payload))
    assert out is not None, f"rung declined: {declines}"
    repaired = out[0][1].resolved_text
    assert repaired.count("class KeywordMatcher") == 1
    assert repaired.startswith("namespace duckdb {")  # structure intact


def test_ascii_garbage_message_still_declines_with_no_name():
    """The negative control: a diagnostic that names nothing still
    declines honestly through the same journal reason."""
    declines: list[dict] = []
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/matcher.cpp",
        language="cpp", conflict_type="UU", unit_id="d0",
        unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=_DUP_BUFFER),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text=_DUP_BUFFER),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text=_DUP_BUFFER),
        original_worktree_text=_DUP_BUFFER, marker_span=None)
    accepted = [(unit, _cand(_DUP_BUFFER, cid="d0:llm"))]
    out = _try_duplicate_eradication_repair(
        [SimpleNamespace(message="cc failed: nonzero exit")],
        _DUP_BUFFER, accepted, 0,
        journal=lambda name, payload: declines.append(payload))
    assert out is None
    assert declines and declines[0]["reason"] == "no_name_in_diagnostic"


def test_a_redefinition_of_an_operator_engages_dup_eradication():
    """The diagnostic names an operator (redefinition of 'Vec
    operator+(...)'). The region scan and the survivor check each built
    a word-boundary pattern for that name, which no operator-tailed
    symbol satisfies: the regions came up empty, and had they not, the
    survivor would have read as absent. The plan's symbol boundary
    finds the definition."""
    buf = (
        "struct Vec {\n"
        "    int x;\n"
        "};\n"
        "Vec operator+(const Vec& a, const Vec& b) { return Vec{a.x + b.x}; }\n"
        "int pad() { return 1; }\n"
        "Vec operator+(const Vec& a, const Vec& b) { return Vec{a.x + b.x}; }\n")
    declines: list[dict] = []
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/vec.cpp",
        language="cpp", conflict_type="UU", unit_id="d4",
        unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=buf),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=buf),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=buf),
        original_worktree_text=buf, marker_span=None)
    accepted = [(unit, _cand(buf, cid="d4:llm"))]
    out = _try_duplicate_eradication_repair(
        [SimpleNamespace(message=(
            "src/vec.cpp:90:21: error: redefinition of "
            "'Vec operator+(const Vec&, const Vec&)'"))],
        buf, accepted, 0,
        journal=lambda name, payload: declines.append(payload))
    assert out is not None, f"rung declined: {declines}"
    repaired = out[0][1].resolved_text
    assert repaired.count("Vec operator+(const Vec& a, const Vec& b)") == 1
    assert "struct Vec {" in repaired and "int pad() { return 1; }" in repaired


def test_a_redefinition_of_operator_shift_does_not_strip_to_bare_operator():
    """The diagnostic names operator<< (redefinition of 'Stream&
    operator<<(...)') beside another operator overload (operator==).
    Stripping '<>' turned operator<< into the bare keyword 'operator',
    which matched operator== as well and left three regions so the rung
    declined."""
    buf = (
        "struct Vec {\n"
        "    int x;\n"
        "};\n"
        "bool operator==(const Vec& a, const Vec& b) { return a.x == b.x; }\n"
        "int operator<<(int s, const Vec& v) { return s + v.x; }\n"
        "int pad() { return 1; }\n"
        "int operator<<(int s, const Vec& v) { return s + v.x; }\n")
    declines: list[dict] = []
    unit = ConflictUnit(
        session_id="s", step_index=0, path="src/vec.cpp",
        language="cpp", conflict_type="UU", unit_id="d5",
        unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=buf),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=buf),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=buf),
        original_worktree_text=buf, marker_span=None)
    accepted = [(unit, _cand(buf, cid="d5:llm"))]
    out = _try_duplicate_eradication_repair(
        [SimpleNamespace(message=(
            "src/vec.cpp:7:5: error: redefinition of "
            "'int operator<<(int, const Vec&)'"))],
        buf, accepted, 0,
        journal=lambda name, payload: declines.append(payload))
    assert out is not None, f"rung declined: {declines}"
    repaired = out[0][1].resolved_text
    assert repaired.count("int operator<<(int s, const Vec& v)") == 1
    assert "bool operator==(const Vec& a, const Vec& b)" in repaired
