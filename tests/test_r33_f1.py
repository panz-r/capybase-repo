"""R33-F1 — the post-acceptance frame-take override: when the
buffer a stall-frame take would replace carries an intent-consult
DECISION (the seat asked and chose — keep or rewrite), the take
declines and the honest escalation stands. Found on duckdb-0143
(R33 certificate run 4): the consult endorsed the landed buffer,
the write shipped it, four pre-continue builds failed on
environmental breakage, and the frame take overwrote the endorsed
buffer with the other side — on probe evidence the corpus has
repeatedly shown unreliable in environmentally broken trees."""

from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock

from capybase.config import Config
from capybase.orchestrator import Orchestrator
from tests.conftest import git


def _fork_orch(tmp_path, endorsed: bool):
    """An orchestrator whose stall-frame fork is armed, the buffer is
    a written file, the stage sides exist, and the gate makes EXACTLY
    ONE side clean (replayed) — the deterministic take would fire."""
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "k.txt").write_text("x\n")
    git(repo, "add", "-A")
    git(repo, "-c", "user.email=t@t", "-c", "user.name=t",
        "commit", "-qm", "b")
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    orch = Orchestrator(cfg, repo=str(repo), resolution_engine=None,
                        out=lambda *_a, **_k: None)
    orch.config.features.stall_frame_decision = True

    endorsed_text = "# the consult-endorsed landing\nENDORSED\n"
    (repo / "app.py").write_text(endorsed_text)
    orch._stall_attributed_path = lambda result: "app.py"
    orch._step_merged_paths = lambda result, **k: ["app.py"]
    orch._stall_stage_sides = lambda path: {
        "current": "CUR-FRAME\n", "replayed": "REP-FRAME\n"}

    def _gate(result, *, stage=True):
        return (repo / "app.py").read_text().startswith("REP-FRAME")
    orch._micro_re_gate = _gate
    if endorsed:
        # RR31-32: session-scoped (path-keyed) — the endorsement
        # protects every later step, matching the question latch
        orch._intent_consult_decided = {"app.py"}
    return orch, repo, endorsed_text


def _result():
    return NS()


def test_r33_f1_frame_take_declines_over_a_consult_decision(tmp_path):
    """R33-F1 (fails pre-fix): the deterministic single-frame take
    fires on exactly-one-clean — with a consult decision recorded for
    the path it must DECLINE instead, leaving the endorsed buffer on
    disk and the honest escalation standing, the decline journaled."""
    orch, repo, endorsed = _fork_orch(tmp_path, endorsed=True)
    took = orch._try_stall_frame_fork(_result())
    assert took is False
    assert (repo / "app.py").read_text() == endorsed
    outs = [e.payload.get("outcome") for e in orch.journal.read_events()
            if e.event_type == "stall_coherence_decision"]
    assert "declined_intent_consult_decided" in outs, outs


def test_r33_f1_take_still_lands_without_an_endorsement(tmp_path):
    """Control (green both sides): with NO consult decision on the
    path, the deterministic take lands exactly as today — the reorder
    changes nothing outside the endorsed class."""
    orch, repo, _ = _fork_orch(tmp_path, endorsed=False)
    took = orch._try_stall_frame_fork(_result())
    assert took is True
    assert (repo / "app.py").read_text().startswith("REP-FRAME")
    outs = [e.payload.get("outcome") for e in orch.journal.read_events()
            if e.event_type == "stall_coherence_decision"]
    assert "frame_replayed" in outs, outs
