"""M12-1 (S30-22): THE PYTHON DUP-FAMILY ANSWER — the registered
follow-up from S30-21b, pinned.

The duplicate_definition validator (stdlib ast, per-scope) is the
diagnostic authority; the region finder is the validator's own finder
expanded to statement regions (node.lineno..end_lineno — no parallel
regex scanner to drift); the victim rules are the C doctrine unchanged
(identical wsnorm -> drop the second; verbatim-in-original -> drop the
kept-base copy; otherwise decline); the rails are the parse plus the
duplicate-persists / survivor-present re-checks."""

from __future__ import annotations

import tempfile
from pathlib import Path

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.config import Config
from capybase.orchestrator import (
    Orchestrator,
    _py_dup_eradication_regions,
    _py_name_def_count,
    _try_duplicate_eradication_repair,
)
from capybase.verification import VerificationFailure
from tests.conftest import git

# The sklearn-0005 live shape: the assembly kept the pre-merge copy AND
# emitted the side's fresh assignment (same scope).
ORIGINAL = (
    "import numpy as np\n"
    "transformed = np.asarray(X)\n"
    "\n"
    "def predict(m):\n"
    "    return m\n")
ASSEMBLY_KEPT_BASE = (
    "import numpy as np\n"
    "transformed = np.asarray(X)\n"
    "transformed = np.asarray(X, dtype=float)\n"
    "\n"
    "def predict(m):\n"
    "    return m\n")

# RR39-03 moved-law carry: the e2e's assembly is a FUNCTION duplicate
# now — the whole-file gate no longer declines VARIABLE duplicates
# (severity routes at the Phase-B boundary; the landed law "even NEW
# variable duplicates won't block a correct merge"), and the
# gate-decline -> S30-21b wiring -> S30-22 eradication chain the e2e
# exercises needs the still-declining class.
ORIGINAL_FUNC = (
    "import numpy as np\n"
    "def _fit(X):\n"
    "    return np.asarray(X)\n"
    "\n"
    "def predict(m):\n"
    "    return m\n")
ASSEMBLY_FUNC_KEPT_BASE = (
    "import numpy as np\n"
    "def _fit(X):\n"
    "    return np.asarray(X)\n"
    "def _fit(X):\n"
    "    return np.asarray(X, dtype=float)\n"
    "\n"
    "def predict(m):\n"
    "    return m\n")


def _unit(original=ORIGINAL):
    return ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        unit_id="a.py:1:0", unit_kind="whole_file", marker_span=None,
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="x\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="y\n"),
        original_worktree_text=original)


def _cand(text, cid="c"):
    return CandidateResolution(
        candidate_id=cid, unit_id="a.py:1:0", model_name="m",
        prompt_version="v", resolved_text=text)


def _dup_failure(name="transformed", kind="variable", line=3):
    return VerificationFailure(
        validator="duplicate_definition", severity="error",
        message=(f"line {line}: {kind} '{name}' defined more than once "
                 f"in the same scope"),
        detail={})


# ---------------------------------------------------------------------------
# the finder
# ---------------------------------------------------------------------------

def test_finder_same_scope_variable_duplicate():
    regions = _py_dup_eradication_regions(
        "transformed", ASSEMBLY_KEPT_BASE, kind="variable")
    assert regions == [(1, 1), (2, 2)]


def test_finder_function_duplicate_and_region_spans():
    src = ("def fit(X):\n"
           "    return X\n"
           "def other():\n"
           "    pass\n"
           "def fit(X, y=None):\n"
           "    return X + y\n")
    regions = _py_dup_eradication_regions("fit", src, kind="function")
    # full statement spans: (0,1) and (4,5)
    assert regions == [(0, 1), (4, 5)]


def test_finder_per_scope_no_cross_function_collision():
    """The validator's semantics: two function-body assignments are
    DIFFERENT scopes — no regions, no repair (the C-side doctrine's
    scope discipline, for free)."""
    src = ("def a():\n"
           "    transformed = 1\n"
           "    return transformed\n"
           "def b():\n"
           "    transformed = 2\n"
           "    return transformed\n")
    assert _py_dup_eradication_regions("transformed", src) == []


def test_finder_unparseable_returns_none_and_count_zero():
    assert _py_dup_eradication_regions("x", "def f(:\n") is None
    assert _py_name_def_count("x", "def f(:\n") == 0
    assert _py_name_def_count("transformed", ASSEMBLY_KEPT_BASE) == 2


# ---------------------------------------------------------------------------
# the rung (victim rules + rails + declines)
# ---------------------------------------------------------------------------

def _rung(assembly, failures=None, original=ORIGINAL):
    journal = []
    out = _try_duplicate_eradication_repair(
        failures or [_dup_failure()], original,
        [(_unit(original), _cand(assembly))], 0,
        journal=lambda n, p: journal.append((n, p)))
    return out, journal


def test_rung_drops_the_kept_base_copy():
    out, journal = _rung(ASSEMBLY_KEPT_BASE)
    assert out is not None and journal == []
    unit_new, cand_new = out[0]
    assert cand_new.provenance == "deterministic_dup_eradication"
    assert "pre-merge copy" in cand_new.explanation
    assert cand_new.resolved_text.count("transformed =") == 1
    assert "dtype=float" in cand_new.resolved_text


def test_rung_identical_echo_drops_the_second():
    assembly = ORIGINAL.replace(
        "transformed = np.asarray(X)\n",
        "transformed = np.asarray(X)\ntransformed = np.asarray(X)\n")
    out, _ = _rung(assembly)
    assert out is not None
    assert "identical duplicate" in out[0][1].explanation
    assert out[0][1].resolved_text.count("transformed =") == 1


def test_rung_marker_guard_reads_the_canonical_marker_test():
    """The repaired buffer's marker guard asks the canonical line test. A
    longer same-character run is a banner, not a marker (the exact-7
    law), so content carrying one no longer declines the repair as
    marker-bearing. (A real marker line cannot reach the guard on the
    Python side — the parse rail declines the assembly first; the C
    side's pin is tests/test_sprint18_micro_repair.py's.)"""
    original = ORIGINAL.replace(
        "import numpy as np\n",
        "import numpy as np\n# <<<<<<<< a divider, not a marker\n")
    assembly = original.replace(
        "transformed = np.asarray(X)\n",
        "transformed = np.asarray(X)\ntransformed = np.asarray(X)\n")
    out, journal = _rung(assembly, original=original)
    assert out is not None, journal          # pre-fix: markers_in_repaired
    assert "identical duplicate" in out[0][1].explanation


def test_rung_true_divergence_declines_and_journals():
    """NEITHER region verbatim in the original (both fresh, both
    different) — an overload or genuine divergence is the LLM's call."""
    original = ("import numpy as np\n"
                "def predict(m):\n"
                "    return m\n")
    assembly = ("import numpy as np\n"
                "transformed = asarray(X)\n"
                "transformed = csr_matrix(X)\n"
                "\n"
                "def predict(m):\n"
                "    return m\n")
    out, journal = _rung(assembly, original=original)
    assert out is None
    assert journal == [("dup_eradication_declined",
                        {"reason": "semantic_divergence"})]


def test_rung_three_copies_declines():
    assembly = ORIGINAL.replace(
        "transformed = np.asarray(X)\n",
        "transformed = np.asarray(X)\n"
        "transformed = np.asarray(X)\n"
        "transformed = np.asarray(X, dtype=float)\n")
    out, journal = _rung(assembly)
    assert out is None
    assert journal[0][1]["reason"] == "region_count_3"


def test_rung_no_name_declines_on_unrelated_failures():
    out, journal = _rung(
        ASSEMBLY_KEPT_BASE,
        failures=[VerificationFailure(
            validator="syntax", severity="error",
            message="SyntaxError: invalid syntax (at line 2)", detail={})])
    assert out is None
    assert journal[0][1]["reason"] == "no_name_in_diagnostic"


# ---------------------------------------------------------------------------
# THE BEAM END-TO-END (the registered target shape)
# ---------------------------------------------------------------------------

def _orch(tmp_path, name):
    repo = Path(tempfile.mkdtemp(prefix=f"{name}-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def _substrate(assembly, original=ORIGINAL):
    # Realistic sides: BOTH carry the duplicate (the model's dup is in
    # the conflict region's own text), so the side-pick rung's gate
    # rejects them and the eradication runs — a side that compiled
    # clean would legitimately rescue instead (the side-pick doctrine).
    _u = _unit(original).model_copy(update={
        "current": ConflictSide(
            label="CURRENT_UPSTREAM_SIDE", text=assembly),
        "replayed": ConflictSide(
            label="REPLAYED_COMMIT_SIDE", text=assembly),
    })
    return [(_u, _cand(assembly))]


def test_beam_rescues_the_duplicate_assembly_end_to_end(tmp_path):
    """THE REGISTERED SHAPE, end to end: the assembly PARSES (every
    syntax rung declines on it) but the whole-file gate rejects it on
    duplicate_definition — the S30-21b wiring feeds the live diagnostic
    to the rounds, and the S30-22 eradication drops the kept-base copy;
    the gate passes; the beam rescues.

    RR39-03 moved-law carry: the assembly's duplicate is a FUNCTION
    now (the variable shape the test pinned no longer declines —
    severity routes at the Phase-B boundary, "even NEW variable
    duplicates won't block a correct merge")."""
    orch = _orch(tmp_path, "s30-22-e2e")
    # escalated failures: stale per-unit splice diagnostics (the
    # mismatch family the assembly no longer carries)
    failures = [VerificationFailure(
        validator="syntax", severity="error",
        message=("SyntaxError: closing parenthesis ')' does not match "
                 "opening parenthesis '[' (at line 2)"),
        detail={})]
    beam = orch._terminal_beam_rescue(
        "a.py", _substrate(ASSEMBLY_FUNC_KEPT_BASE, ORIGINAL_FUNC),
        failures)
    assert beam is not None, "the dup-eradication rung must rescue"
    kinds = [e.event_type for e in orch.journal.read_events()]
    assert "beam_assembly_gate_declined" in kinds
    assert beam[0][1].provenance == "deterministic_dup_eradication"
    assert beam[0][1].resolved_text.count("def _fit") == 1
