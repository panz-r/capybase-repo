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
    for py in sorted(SRC.glob("*.py")):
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
