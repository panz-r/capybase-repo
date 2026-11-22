"""Reproduction: a whole-file-validation escalation must reach the interactive fallback.

A multi-unit conflict where each unit resolves cleanly in isolation, but the
combined splice fails whole-file validation, escalates from run(). The
interactive fallback (wired in rebase()) must fire on that escalation when a TTY
is present — this is exactly the case it's built for (CEGIS exhausted → human
resolves the stubborn cross-unit error). A prior run aborted instead of offering
the menu.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import ResolutionEngine

@pytest.fixture(autouse=True)
def _no_patch_map(monkeypatch):
    """P21's coarse kill switch: the whole patch-map layer (shadow
    passes + the rescue) is default-ON; THIS suite tests the resolver's
    own machinery, which is the layer's designated fall-through — run
    it with the layer off."""
    monkeypatch.setenv("CAPYBASE_PATCH_MAP", "0")


from tests.conftest import git
from tests.test_interactive_fallback import (
    ScriptedReader, _config, _force_interactive,
)


class WholeFileFailingClient:
    """Returns resolutions that each pass per-unit validation but fail the
    whole-file check when combined (an unclosed delimiter / duplicate symbol).

    For a multi-unit conflict, each unit's resolution is individually valid but
    the splice of all of them is structurally broken — the whole-file validator
    catches it, CEGIS can't repair it within budget, and run() escalates.
    """

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls += 1
        # A resolution that passes per-unit checks (no markers, splices in scope)
        # but contributes to a whole-file failure when combined. Using a payload
        # that the validators accept per-unit.
        return LLMResponse(text=json.dumps({
            "resolved_text": "    x = 1\n",
            "explanation": "merge",
            "self_reported_confidence": 0.8,
        }))


def _multi_unit_repo(repo: Path) -> dict:
    """A repo ready for capybase to rebase feat onto main (clean, no rebase yet).

    feat and main both diverge on the same lines of app.py → a real conflict
    when feat is replayed onto main. capybase owns the rebase start.
    """
    base = "def f():\n    a = 1\n    b = 2\n    return a + b\n"
    upstream = "def f():\n    a = 10\n    b = 2\n    return a + b\n"
    replayed = "def f():\n    a = 1\n    b = 20\n    return a + b\n"
    (repo / "app.py").write_text(base)
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text(replayed)
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "feat")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text(upstream)
    git(repo, "add", "app.py"); git(repo, "commit", "-q", "-m", "main")
    git(repo, "checkout", "-q", "feat")  # leave on feat, clean → capybase rebase owns start
    return {"repo": repo, "path": "app.py"}




def _two_step_repo(repo: Path) -> dict:
    """RR45-08: a GENUINE two-step rebase — the feat branch carries TWO
    commits, each touching a DIFFERENT file, and main diverges on both:
    the replay stops once per commit (two escalations at two STEPS)."""
    (repo / "first.py").write_text("def f():\n    a = 1\n    return a\n")
    (repo / "second.py").write_text("def g():\n    b = 1\n    return b\n")
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "base")
    git(repo, "branch", "feat")
    git(repo, "checkout", "-q", "feat")  # commit the feat side ON feat
    (repo / "first.py").write_text("def f():\n    a = 2\n    return a\n")
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "feat1")
    (repo / "second.py").write_text("def g():\n    b = 2\n    return b\n")
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "feat2")
    git(repo, "checkout", "-q", "main")
    (repo / "first.py").write_text("def f():\n    a = 10\n    return a\n")
    (repo / "second.py").write_text("def g():\n    b = 10\n    return b\n")
    git(repo, "add", "-A"); git(repo, "commit", "-q", "-m", "main")
    git(repo, "checkout", "-q", "feat")
    return {"repo": repo}


def test_second_escalation_also_reaches_interactive_fallback(repo, monkeypatch):
    """After the human resolves one escalation, a LATER escalation (at a
    NEW step) must ALSO reach the interactive fallback — not silently
    abort.

    Regression: interactive_resolve re-entered run() recursively. The
    interactive guard fired once at the top of rebase(); when the
    re-entered run() hit a new escalation, it returned through
    interactive_resolve straight to abort — the guard never re-offered
    the menu. The human got an abort instead of a prompt for the second
    conflict.

    RR45-08 -> RR46-05 (the discriminating drive, no longer withheld):
    the old fixture forced only second.py — step 1's scripted candidate
    PASSED real whole-file validation, the drive escalated ONCE, and
    the >= 1 assert could not see the re-entry re-offer law it named
    (the ledger's conflation rationale was refuted by probe: renders
    fire once per escalation ENTRY and the paste/edit re-offer loops
    re-run _interactive_menu WITHOUT re-rendering). Forcing validation
    to fail ALWAYS (both files, every call) yields renders at TWO
    DISTINCT REBASE STEPS — step 1's menu is edit-resolved by the
    scripted human (the rebase advances), the later step's menu is
    skipped — with every scripted response consumed in order. A
    regression (the guard never re-offering after the first menu)
    renders at one step only and fails this pin. The render stream is
    keyed by REBASE STEP (the ledger's own design), not raw count."""
    from capybase.conflict_model import VerificationFailure
    from capybase.verification import VerificationResult

    ctx = _two_step_repo(repo)
    cfg = _config(ctx["repo"])
    cfg.validation.require_whole_file_validation = True
    engine = ResolutionEngine(cfg.model, client=WholeFileFailingClient())

    presented = {"n": 0}
    renders: list[tuple[int, str]] = []

    # step 1: edit-mode resolves first.py; step 2: skip ("3")
    responses = ["2", "", "3"]

    def reader(prompt: str, **_kw) -> str:
        resp = responses.pop(0) if responses else "3"
        if "Press Enter when done" in prompt or prompt == "":
            (ctx["repo"] / "first.py").write_text(
                "def f():\n    a = 12\n    return a\n"
            )
        return resp

    orch = Orchestrator(
        cfg, repo=str(ctx["repo"]), resolution_engine=engine,
        stdin_reader=reader, out=lambda *_a, **_k: None,
    )
    _force_interactive(orch)

    real_vf = orch.verification.verify_file

    def fail_always(path, language, original, resolutions, **kwargs):
        res = real_vf(path, language, original, resolutions, **kwargs)
        if not res.passed:
            return res
        return VerificationResult(
            candidate_id=res.candidate_id, unit_id=res.unit_id,
            passed=False,
            hard_failures=[VerificationFailure(
                validator="syntax", severity="error",
                message="whole-file validation failed: unclosed "
                        "delimiter",
            )],
            warnings=res.warnings, features=res.features,
        )

    monkeypatch.setattr(orch.verification, "verify_file", fail_always)

    real_render = orch._render_unit_interactive

    def step_keyed_render(unit, prior_outcomes):
        presented["n"] += 1
        renders.append((orch.step, str(getattr(unit, "path", "?"))))
        return real_render(unit, prior_outcomes)

    monkeypatch.setattr(orch, "_render_unit_interactive", step_keyed_render)

    result = orch.rebase("main")
    # THE RE-ENTRY RE-OFFER LAW, DISCRIMINATING (RR46-05): the menu
    # presented at TWO DISTINCT REBASE STEPS (probed at this head:
    # [(1, first.py), (3, second.py)] — a regression that never
    # re-offers renders at one step only and fails), and the scripted
    # human's responses were consumed in order (none left).
    steps_that_reached_the_menu = {step for step, _ in renders}
    assert len(steps_that_reached_the_menu) >= 2, renders
    assert not responses, (
        f"scripted responses left unconsumed: {responses}")
