"""TRIAL-R53 fix pins — R53-IC1: the S30-240 stragglers.

THE PROBED DRIVER (duckdb-0102, 26.9 minutes in): a Phase-2 full-tree
build timed out at 120s (a serial cold duckdb build — R51-IC4 made
long builds the NORM), the timeout detector fired, and the handler
called ``_p2_bs.note_timeout(...)`` — an API S30-240 removed WITH the
entire build-timeout state machine ("no project-independent cap can
know whether a tree needs 3s or 3000s"). ``test_build_state_machine``
pins the method's ABSENCE; the orchestrator's call site was a straggler
the sweep missed, dormant on the rare path until this trial. The
AttributeError escalated the whole case to INFRA_LOST at sim 0.852 —
scoreable content thrown away on a harness bug.

THE LAW (S30-240's own, enforced module-wide now): the removed API
surface stays removed — ZERO references in src/ (a phantom call on an
untested path is a latent AttributeError), and the builds stay
unbounded (``_run_raw_test`` passes ``timeout=None``; the case-level
budget is the backstop).
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "src" / "capybase"

#: S30-240's removed build-timeout state machine — the API surface that
#: must NEVER reappear as a call or read (the tracker no longer carries
#: any of it; test_build_state_machine pins the attribute absences).
_REMOVED_API = (
    "note_timeout",
    "note_recoverable_retry",
    "full_build_available",
    "degrade_reason",
    "timeout_count",
)


def test_removed_timeout_api_has_zero_src_references():
    """duckdb-0102's AttributeError, generalized: any reference to the
    removed API in production code is a latent crash on an untested
    path (RED at HEAD: orchestrator.py's note_timeout call)."""
    offenders: dict[str, list[str]] = {}
    for py in sorted(SRC.rglob("*.py")):   # RR46-72: recursive — the
        # docstring claims all of src/; the old top-level glob never
        # saw the three subpackages (36 files)
        if py.name == "__init__.py" and py.parent != SRC:
            continue
        for i, line in enumerate(py.read_text().splitlines(), 1):
            code = line.split("#", 1)[0]
            for name in _REMOVED_API:
                if re.search(rf"\b{name}\b", code):
                    offenders.setdefault(f"{py.name}:{i}", []).append(name)
    assert not offenders, offenders


def test_run_raw_test_builds_unbounded():
    """S30-240's unbounded-builds law at the R53 seat: _run_raw_test
    passes timeout=None (the 120s cap was the straggler that PRODUCED
    the timeout; the case-level budget is the backstop)."""
    src = (REPO / "src" / "capybase" / "orchestrator.py").read_text()
    assert "_run_shell_tree(cmd, cwd=str(self.git.repo), timeout=None)" in src, \
        "the _run_raw_test build seat lost its unbounded posture"
    assert "cwd=str(self.git.repo), timeout=120)" not in src, \
        "a per-command build cap returned to the repo-root runner"


def test_phase2_timeout_probe_needs_no_state_machine():
    """The timeout's observability is the PROBE event (outcome='timeout'
    — journal-only), never a state-machine note; the tracker carries no
    degradation fields to write into (S30-240, pinned at the class)."""
    import sys
    sys.path.insert(0, str(REPO / "src"))
    from capybase.verification import BuildStateTracker
    bs = BuildStateTracker()
    for name in _REMOVED_API:
        assert not hasattr(bs, name), name


# --- R53-IC2: the add_add consult's confidence bar -------------------------

def _add_add_drive(monkeypatch, tmp_path, choice, probabilities):
    """The consult through the real seat: canned decision outcome,
    the RR30 family's world/orch/stash harness."""
    from types import SimpleNamespace as _NS
    from tests.test_composition_guard_r31 import _orch
    from tests.test_r35_f1 import STRUCTURAL, _add_add_world, _stash
    import capybase.decisions as _dec
    from capybase.composition_guard import add_add_consult
    unit, cand = _add_add_world()
    orch = _orch(tmp_path, "r53ic2")
    orch.config.features.add_add_consult = True
    _stash(orch)

    def _fake_ask(client, question, unit_key=None):
        return _NS(ok=True, answer=_NS(choice=choice,
                                       probabilities=probabilities))
    monkeypatch.setattr(_dec, "ask_question", _fake_ask)
    return add_add_consult(orch, "new.py", [(unit, cand)], STRUCTURAL)


def test_r53_ic2_coin_flip_take_declines(monkeypatch, tmp_path):
    """THE R53 DRIVER (cython-0110): the seat chose take_current_file
    at p=0.5086 — a coin flip — and the wholesale take dropped the
    loser's construction (loser-preservation .23 vs the human's both-
    sides merge; NEAR_MATCH .853). Below the bar the take declines to
    the default path, exactly like prusaslier-0044's abstention."""
    out, kind, payload = _add_add_drive(
        monkeypatch, tmp_path, "take_current_file",
        {"take_current_file": 0.5086, "take_replayed_file": 0.4023,
         "NONE_OF_THE_ABOVE": 0.0891})
    assert out is None and kind == "add_add_consult_declined"
    assert payload["action"] == "kept_structural_low_confidence"
    assert payload["take_probability"] == 0.5086


def test_r53_ic2_confident_take_still_takes(monkeypatch, tmp_path):
    """A supermajority choice keeps the wholesale take — the bar
    guards coin flips, not the seat's authority (the corpus census:
    add/add is a one-side take in ~92% of cases)."""
    from tests.test_r35_f1 import STRUCTURAL
    out, kind, payload = _add_add_drive(
        monkeypatch, tmp_path, "take_current_file",
        {"take_current_file": 0.84, "take_replayed_file": 0.10,
         "NONE_OF_THE_ABOVE": 0.06})
    # RR47-24: the buffer-identity legs were decorative under the
    # disjunction (C alone satisfied — a regression returning
    # (None, "add_add_file_taken", ...) passed with the stamps intact
    # and the buffer lost). Asserted flat: the take RETURNS a buffer,
    # and it is not the structural no-op.
    assert out is not None, (kind, payload)
    assert out != STRUCTURAL
    assert payload["action"] == "wholesale_current"
    assert kind == "add_add_file_taken"


def test_r53_ic2_bar_edge_and_no_probabilities_law(monkeypatch, tmp_path):
    """At-or-above the bar takes (>= 0.60); probabilities=None keeps
    the choice-governs law (RR30-28's control — the client sent no
    confidence signal, none is invented)."""
    from tests.test_r35_f1 import STRUCTURAL
    out, kind, _ = _add_add_drive(
        monkeypatch, tmp_path, "take_replayed_file",
        {"take_replayed_file": 0.60, "take_current_file": 0.30,
         "NONE_OF_THE_ABOVE": 0.10})
    assert kind == "add_add_file_taken"
    out2, kind2, payload2 = _add_add_drive(
        monkeypatch, tmp_path, "take_replayed_file", None)
    assert kind2 == "add_add_file_taken"
    assert payload2["action"] == "wholesale_replayed"


def test_r53_ic2_probability_wall_is_finite():
    """RF-723's law at the UTILITY (the RR36 census caught the bare
    float(); the SEAT-level arm is driven next door by the nan
    decline test — RF-913-compliant overall, retitled per RR47-24):
    not first-party — a "nan" take-probability must wall to 0.0 and
    DECLINE (NaN < bar compares False; the coin-flip take would have
    sailed through as 'confident' — the _safe_conf disease)."""
    from capybase.numeric import finite_float
    assert finite_float("nan", default=0.0) == 0.0
    assert finite_float(None, default=0.0) == 0.0
    assert finite_float("junk", default=0.0) == 0.0
    assert finite_float(True, default=0.0) == 0.0
    assert finite_float(0.84) == 0.84


def test_r53_ic2_nan_probability_declines_the_take(monkeypatch, tmp_path):
    """The nan arm through the real seat: choice names a side, the
    probability is nan — the bar reads 0.0 and declines."""
    out, kind, payload = _add_add_drive(
        monkeypatch, tmp_path, "take_current_file",
        {"take_current_file": float("nan")})
    assert out is None and kind == "add_add_consult_declined"
    assert payload["action"] == "kept_structural_low_confidence"
    assert payload["take_probability"] == 0.0
