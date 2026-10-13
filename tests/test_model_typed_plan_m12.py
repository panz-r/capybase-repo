"""M12-1 (S30-21): THE MODEL TYPED-PLAN RUNG — the last-mile contract's
model leg, pinned at the helper level.

The rung engages at a unit's no-progress stall when the candidate's OWN
text is defective under every seam-forgiving probe form (S30-19's
sklearn-0005 finding: the model's candidates repeatedly carry their own
defect). One focused re-ask whose synthesized CEGIS failure carries the
typed plan (family, the defect's line in the candidate's OWN text, the
fragment-parses contract); admission is two-gated (own-text probes +
the full verify)."""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

from capybase.conflict_model import (
    CandidateResolution,
    ConflictSide,
    ConflictUnit,
)
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from tests.conftest import git

# The own-defect shape: the ')' closing while '[' pends fails EVERY
# probe form (the synthetic quotes cannot bracket away a bracket
# defect), and the closer scanner names it at the candidate's own line 2.
OWN_DEFECT = "def f(x):\n    return [g(x))\n"
CLEAN = "def f(x):\n    return [g(x)]\n"
TDQ = chr(34) * 3
# A seam-shaped fragment: a docstring OPENER whose closer lives in a
# LATER region — parses only under append(q) (probe-INNOCENT, the
# assembly-pass rescue's territory, not this rung's).
SEAM_OPENER = 'def f():\n    """opening prose of a cut docstring\n'
# Non-whitespace-equal AND still probe-failing (the reroll skip must
# not eat it): the bracket defect plus a distinguishing comment.
STILL_DEFECT = "def f(x):\n    return [g(x))  # oops\n"


def _orch(tmp_path, name, *, flag=True):
    repo = Path(tempfile.mkdtemp(prefix=f"{name}-")) / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.future.enable_model_typed_plan = flag
    # the fake validations are SimpleNamespaces; the journal's
    # store_validation path expects the full VerificationResult shape
    cfg.journal.store_validations = False
    return Orchestrator(cfg, repo=str(repo), resolution_engine=None)


def _unit():
    original = (
        "def f():\n"
        "    y = 1\n"
        "<<<<<<<\n"
        "=======\n"
        ">>>>>>>\n"
        "    z = 2\n")
    return ConflictUnit(
        session_id="s", step_index=1, path="a.py", language="python",
        unit_id="a.py:2-2", unit_kind="text_marker_block",
        marker_span=(2, 2),
        base=ConflictSide(label="BASE", text=""),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text="ok\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text="ok\n"),
        original_worktree_text=original)


def _cand(text, cid="c1"):
    return CandidateResolution(
        candidate_id=cid, unit_id="a.py:2-2", model_name="m",
        prompt_version="v", resolved_text=text)


def _outcome():
    return SimpleNamespace(
        accepted=None, validation=None, escalated=None,
        retry_count=0, reason="", _typed_plan_tried=False)


class _Engine:
    def __init__(self, results=None, error=None):
        self.results = list(results or [])
        self.error = error
        self.calls = []

    def propose(self, unit, context, *, failures=None,
                prev_candidate=None, n_samples=1, attempt=0, **kw):
        self.calls.append({
            "failures": failures,
            "prev_candidate": prev_candidate,
            "attempt": attempt,
            "n_samples": n_samples,
        })
        if self.error is not None:
            raise self.error
        return list(self.results)


class _Ver:
    def __init__(self, passed):
        self.passed = passed

    def verify(self, unit, cand):
        return SimpleNamespace(
            passed=self.passed, warnings=[], hard_failures=[])


def _run(orch, cand, *, validation_failures=None):
    validation = SimpleNamespace(
        hard_failures=validation_failures or [])
    return orch._try_model_typed_plan(
        orch_unit := _unit(), None, (out := _outcome()), cand,
        validation, 2), orch_unit, out


def _events(orch, kind):
    return [e.payload for e in orch.journal.read_events()
            if e.event_type == kind]


def test_flag_off_returns_none_without_journal(tmp_path):
    orch = _orch(tmp_path, "tp-flag-off", flag=False)
    orch.resolution_engine = _Engine(results=[_cand(CLEAN, "c2")])
    orch.verification = _Ver(passed=True)
    got, _, _ = _run(orch, _cand(OWN_DEFECT))
    assert got is None
    assert orch.journal.read_events() == [] or not [
        e for e in orch.journal.read_events()
        if e.event_type.startswith("typed_plan_")]


def test_probe_innocent_candidates_are_not_the_rungs_territory(tmp_path):
    """Clean text AND seam-shaped fragments (probe-parsable under
    prepend(q)) both decline BEFORE engagement — the stall's cause is
    the skeleton or beyond, and the typed plan has nothing to name."""
    from capybase.verification import python_fragment_parses
    assert python_fragment_parses(SEAM_OPENER)
    for text in (CLEAN, SEAM_OPENER):
        orch = _orch(tmp_path, "tp-innocent")
        orch.resolution_engine = _Engine()
        orch.verification = _Ver(passed=True)
        got, _, out = _run(orch, _cand(text))
        assert got is None
        assert out.accepted is None
        assert not [e for e in orch.journal.read_events()
                    if e.event_type.startswith("typed_plan_")]


def test_own_defect_engages_and_engine_error_declines(tmp_path):
    """The engaged plan names the family (mismatched_closer) and the
    defect's line in the candidate's OWN text; the synthesized CEGIS
    failure carries the typed contract into the repair prompt."""
    orch = _orch(tmp_path, "tp-engaged")
    engine = _Engine(error=RuntimeError("endpoint down"))
    orch.resolution_engine = engine
    orch.verification = _Ver(passed=True)
    got, _, _ = _run(orch, _cand(OWN_DEFECT))
    assert got is None
    engaged = _events(orch, "typed_plan_engaged")
    assert engaged and engaged[0]["family"] == "mismatched_closer"
    assert engaged[0]["own_line"] == 2
    assert engaged[0]["prior_candidate_id"] == "c1"
    declined = _events(orch, "typed_plan_declined")
    assert declined and declined[0]["reason"] == "engine_error"
    (call,) = engine.calls
    assert call["prev_candidate"].candidate_id == "c1"
    assert call["n_samples"] == 1 and call["attempt"] == 3
    (failure,) = call["failures"]
    assert failure.validator == "syntax"
    assert failure.message.startswith("TYPED REPAIR PLAN")
    assert "candidate's own line 2" in failure.message
    assert failure.detail["typed_plan"]["family"] == "mismatched_closer"


def test_reroll_only_declines_no_fresh_candidate(tmp_path):
    """A whitespace-equal resubmission is a reroll — not a fresh
    candidate (the shatter rescue's anti-reroll law, S28-259.2). The
    S30-21b detail: empty and reroll returns are counted separately
    (M12-2's negative entries need the distinction)."""
    orch = _orch(tmp_path, "tp-reroll")
    orch.resolution_engine = _Engine(results=[
        _cand("", "c-empty"), _cand(OWN_DEFECT + "\n", "c-reroll")])
    orch.verification = _Ver(passed=True)
    got, _, _ = _run(orch, _cand(OWN_DEFECT))
    assert got is None
    declined = _events(orch, "typed_plan_declined")
    assert declined and declined[0]["reason"] == "no_fresh_candidate"
    assert declined[0]["empty_returns"] == 1
    assert declined[0]["reroll_returns"] == 1


def test_still_defective_candidate_declines(tmp_path):
    """The fresh candidate still fails every probe form — the re-ask
    did not eliminate the own defect; declined honestly."""
    orch = _orch(tmp_path, "tp-still")
    from capybase.verification import python_fragment_parses
    assert not python_fragment_parses(STILL_DEFECT)
    orch.resolution_engine = _Engine(results=[_cand(STILL_DEFECT, "c2")])
    orch.verification = _Ver(passed=True)
    got, _, _ = _run(orch, _cand(OWN_DEFECT))
    assert got is None
    declined = _events(orch, "typed_plan_declined")
    assert declined and declined[0]["reason"] == "own_text_still_defective"


def test_clean_candidate_accepted(tmp_path):
    """The two-gated admission: probe-clean own text + full verify pass
    => the outcome resolves via the typed plan (the shatter rescue's
    accept-on-passed precedent, warnings journaled)."""
    orch = _orch(tmp_path, "tp-accepted")
    fresh = _cand(CLEAN, "c2")
    orch.resolution_engine = _Engine(results=[fresh])
    orch.verification = _Ver(passed=True)
    got, _, out = _run(orch, _cand(OWN_DEFECT))
    assert got is not None and out is got
    assert out.accepted is fresh
    assert out.escalated is False
    assert "typed-plan rung" in out.reason
    applied = _events(orch, "typed_plan_applied")
    assert applied and applied[0]["candidate_id"] == "c2"
    assert applied[0]["family"] == "mismatched_closer"
    validated = [e.payload for e in orch.journal.read_events()
                 if e.event_type == "candidate_validated"]
    assert validated and validated[0]["candidate_id"] == "c2"


def test_verify_failed_declines(tmp_path):
    """Probe-clean but the full per-unit verify rejects (the skeleton's
    own stack) — declined; the stall's escalation stands."""
    orch = _orch(tmp_path, "tp-verifyfail")
    orch.resolution_engine = _Engine(results=[_cand(CLEAN, "c2")])
    orch.verification = _Ver(passed=False)
    got, _, _ = _run(orch, _cand(OWN_DEFECT))
    assert got is None
    declined = _events(orch, "typed_plan_declined")
    assert declined and declined[0]["reason"] == "verify_failed"


def test_latched_once_per_outcome(tmp_path):
    """One model call per stalled unit — the second engagement attempt
    returns fast with no new events."""
    orch = _orch(tmp_path, "tp-latch")
    orch.resolution_engine = _Engine(error=RuntimeError("first fails"))
    orch.verification = _Ver(passed=True)
    unit = _unit()
    cand = _cand(OWN_DEFECT)
    out = _outcome()
    validation = SimpleNamespace(hard_failures=[])
    assert orch._try_model_typed_plan(
        unit, None, out, cand, validation, 2) is None
    # re-arm the engine: the latch must still decline instantly
    orch.resolution_engine = _Engine(results=[_cand(CLEAN, "c3")])
    assert orch._try_model_typed_plan(
        unit, None, out, cand, validation, 3) is None
    engaged = _events(orch, "typed_plan_engaged")
    assert len(engaged) == 1
    assert not _events(orch, "typed_plan_applied")


def test_unterminated_string_family_named(tmp_path):
    """The string family: the scanner names the unterminated string's
    line in the candidate's own text (the sklearn-0028 family)."""
    orch = _orch(tmp_path, "tp-string")
    orch.resolution_engine = _Engine(error=RuntimeError("down"))
    orch.verification = _Ver(passed=True)
    text = "x = 1\ny = 'unterminated\nreturn x\n"
    got, _, _ = _run(orch, _cand(text))
    assert got is None
    engaged = _events(orch, "typed_plan_engaged")
    assert engaged and engaged[0]["family"] == "unterminated_string"
    assert engaged[0]["own_line"] == 2
