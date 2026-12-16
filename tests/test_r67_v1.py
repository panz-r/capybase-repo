"""Pins of this fix round without a home in the listed suite files.

The rust pin holds the unit validator's record against the declined
oracle: ``_compile_rust`` answers ``(True, "... not checked")`` whenever
a copy carrying ``include_str!``/``include_bytes!`` cannot be judged
from its temp location, and the unit-level validator took that boolean
for a syntax-checked pass — where the whole-file gate's Rust branch and
the repair-damage revert read the same pair as UNKNOWN.
"""

from __future__ import annotations

import capybase.verification as V
from capybase.conflict_model import (
    ConflictSide,
    ConflictUnit,
    CandidateResolution,
)

#: `_compile_rust`'s own undecidable-location answer (the include_str!
#: temp-copy decline, axum-0005's class)
_UNDECIDABLE = ("rustc temp-copy: include_str/include_bytes "
                "undecidable from this location; not checked")


def _rust_unit() -> ConflictUnit:
    worktree = (
        "pub fn label() -> String {\n"
        "<<<<<<<\n    format!(\"x\")\n=======\n    format!(\"y\")\n>>>>>>>\n"
        "}\n"
    )
    return ConflictUnit(
        session_id="s", step_index=0, path="a.rs", language="rust",
        conflict_type="UU", unit_id="u",
        unit_kind="text_marker_block",
        base=ConflictSide(
            label="BASE",
            text='pub fn label() -> String {\n    format!("x")\n}\n'),
        current=ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text='    format!("x")'),
        replayed=ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text='    format!("y")'),
        original_worktree_text=worktree, marker_span=(1, 5),
    )


def test_rust_validator_abstains_on_the_declined_oracle(monkeypatch):
    """A conflict unit carrying include_str! cannot be judged from a
    temp copy: the compile helper declines with (True, "... not
    checked"). The gate's rust branch and the repair-damage revert read
    that pair as UNKNOWN; the unit validator took the boolean and
    recorded the unit as syntax-checked and passed without a compile —
    a record a downstream reader can only read as evidence the oracle
    never produced. The validator abstains like its siblings."""
    monkeypatch.setattr(
        V.RustSyntaxValidator, "_resolve_compiler",
        lambda self, cfg: "rustc")
    monkeypatch.setattr(V, "_compile_rust",
                        lambda *a, **kw: (True, _UNDECIDABLE))
    v = V.RustSyntaxValidator()
    ctx = V.VerificationContext(
        unit=_rust_unit(),
        candidate=CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v",
            resolved_text='    let s = include_str!("docs.md");'),
        config=V.ValidationConfig(), repo_root="")
    res = v.verify(ctx)
    assert res.passed is True            # an abstention, not a failure
    assert res.unknown is True
    assert res.features.get("rust_syntax_checked") is False
    assert res.features.get("syntax_outcome") == "unknown"
    assert res.features.get("syntax_passed") is not True


def _py_marker_unit() -> ConflictUnit:
    worktree = "def label():\n<<<<<<<\n    return 'x'\n=======\n    return 'y'\n>>>>>>>\n"
    return ConflictUnit(
        session_id="s", step_index=0, path="a.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="text_marker_block",
        base=ConflictSide(label="BASE", text="def label():\n    return 'x'\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="    return 'x'"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="    return 'y'"),
        original_worktree_text=worktree, marker_span=(1, 5),
    )


def test_python_validator_abstains_on_the_declined_oracle(monkeypatch):
    """The Python spelling of the same decline. A py_compile that outlives
    its ceiling answers (True, "py_compile timed out (undecidable)") —
    no "not checked" in the phrase — and the unit validator recorded a
    syntax-checked pass no compile produced, where the rust seat records
    the honest unknown. The sniff reads the constant the compiler answers."""
    monkeypatch.setattr(V, "_compile_python",
                        lambda source: (True, V._PY_COMPILE_UNDECIDABLE))
    v = V.PythonSyntaxValidator()
    ctx = V.VerificationContext(
        unit=_py_marker_unit(),
        candidate=CandidateResolution(
            candidate_id="c", unit_id="u", model_name="m",
            prompt_version="v", resolved_text="    return 'y'"),
        config=V.ValidationConfig(), repo_root="")
    res = v.verify(ctx)
    assert res.passed is True            # an abstention, not a failure
    assert res.unknown is True
    assert res.features.get("python_syntax_checked") is False
    assert res.features.get("syntax_outcome") == "unknown"
    assert res.features.get("syntax_passed") is not True


# --------------------------------------------------------------- py oracle

_PY_UNDECIDABLE = "py_compile timed out (undecidable)"


class _Failure:
    """The one attribute the repair rungs read off a failure."""

    def __init__(self, message: str):
        self.message = message


def _py_unit_and_candidate(text: str):
    """A whole-file python unit whose accepted resolution is ``text``."""
    unit = ConflictUnit(
        session_id="s", step_index=0, path="a.py", language="python",
        conflict_type="UU", unit_id="u", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=""),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=""),
        original_worktree_text=text, marker_span=None,
    )
    cand = CandidateResolution(
        candidate_id="c", unit_id="u", model_name="m",
        prompt_version="v", resolved_text=text,
    )
    return unit, cand


def _probe_undecidable_on(input_text: str):
    """A py_compile stub that TIMES OUT on ``input_text`` and answers a
    clean, decided pass on everything else — the seat shape the timed-out
    probe produces: the oracle on the input decided nothing, the oracle
    on the candidate decided. A boolean read takes the undecidable pair
    for a pass; the decided read declines."""

    def _stub(source):
        if source == input_text:
            return True, _PY_UNDECIDABLE
        return True, "py_compile ok"

    return _stub


def test_pystring_rung_declines_on_a_timed_out_probe(monkeypatch):
    """The pystring closer rung read `_compile_python`'s boolean alone at
    three seats: a spliced buffer with a detected line had `nothing to
    fix` (the compile is the arbiter of the DEFECT), the closer candidate
    was accepted, and the repair's revalidation passed — all three on an
    oracle that never finished. A timed-out probe now declines: the rung
    attempts the closer and ships it only when a compile DECIDED."""
    import capybase.deterministic_rungs as dr

    text = 'x = """\nstill open\n'
    unit, cand = _py_unit_and_candidate(text)
    failures = [_Failure(
        "SyntaxError: unterminated triple-quoted string literal "
        "(detected at line 2)")]
    # the scanner-silent class the compile-judged form exists for
    # (S28-259.1): the scanner sees no imbalance, py_compile decides
    monkeypatch.setattr(V, "_py_string_imbalance", lambda t: None)
    monkeypatch.setattr(V, "_compile_python",
                        _probe_undecidable_on(text))
    out = dr._try_deterministic_pystring_repair(
        failures, text, [(unit, cand)], 0)
    assert out is not None and out[1] == "repaired", out


def test_boundary_glue_arms_run_on_a_timed_out_probe(monkeypatch):
    """The truncated-tail arm's `_compiles` took the boolean alone: on a
    timed-out probe the arm reported `nothing to fix` for a buffer it
    never judged. The glue variants run when the input's compile
    DECIDED, and a variant ships only on a decided pass."""
    from capybase.diagnostic_text import _try_boundary_glue

    text = 'x = """\nstill open\n'
    monkeypatch.setattr(V, "_compile_python",
                        _probe_undecidable_on(text))
    assert _try_boundary_glue(text) is not None


def test_duplicate_eradication_declines_on_a_timed_out_probe(monkeypatch):
    """The deletion repair's python rail read the boolean alone: a
    removed-region candidate whose compile never finished was NOT
    declined as unparseable and shipped. The rail declines when the
    compile did not decide-and-pass."""
    import capybase.deterministic_rungs as dr

    spliced = ("def payload():\n    return 1\n"
               "def payload():\n    return 1\n")
    unit, cand = _py_unit_and_candidate(spliced)
    failures = [_Failure(
        "line 4: function 'payload' defined more than once in the same "
        "scope")]
    monkeypatch.setattr(
        V, "_compile_python",
        lambda source: (True, _PY_UNDECIDABLE))
    out = dr._try_duplicate_eradication_repair(
        failures, spliced, [(unit, cand)], 0)
    assert out is None, out
