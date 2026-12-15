"""The same path's accepted siblings are published to every validator that
composes them.

The sibling-composed buffer — the accepted siblings' text spliced into the
file in place of their conflict blocks — is built by the base class the C,
the Rust and the Python syntax validator share. Only the C validator had
the setter, and the orchestrator published to it alone: a Rust or a Python
unit was judged against a buffer whose other units still stood at one
side's text.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import capybase.adapters.parsers as parsers
from capybase.conflict_model import (
    SIDE_LABEL_BASE,
    SIDE_LABEL_CURRENT_UPSTREAM,
    SIDE_LABEL_REPLAYED,
    ConflictSide,
    ConflictUnit,
)
from capybase.config import Config
from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import CandidateResolution
from capybase.verification import (
    CcsSyntaxValidator,
    PythonSyntaxValidator,
    RustSyntaxValidator,
    ValidationConfig,
    VerificationContext,
    _StandaloneSyntaxValidator,
)


def _orch(repo) -> Orchestrator:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = False
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    return Orchestrator(cfg, repo=str(repo), out=lambda *_a, **_k: None)


def _composing(orch):
    return [v for v in orch.verification.validators
            if isinstance(v, _StandaloneSyntaxValidator)]


def test_every_syntax_validator_takes_the_publication():
    for cls in (PythonSyntaxValidator, RustSyntaxValidator, CcsSyntaxValidator):
        assert hasattr(cls, "set_sibling_resolutions"), cls.__name__


def test_the_publication_reaches_every_composing_validator(repo):
    orch = _orch(repo)
    assert sorted(v.name for v in _composing(orch)) == [
        "ccs_syntax", "python_syntax", "rust_syntax"]
    accepted = SimpleNamespace(unit_id="u1", marker_span=(1, 2))
    cand = SimpleNamespace(resolved_text="x = 1\n")
    orch._step_accepted_by_path = {"app.py": [(accepted, cand)]}
    unit = SimpleNamespace(unit_id="u2", path="app.py", marker_span=(3, 4))
    orch._publish_sibling_resolutions(unit)
    want = {"path": "app.py", "spans": {(1, 2): "x = 1\n"}}
    for v in _composing(orch):
        assert v._sibling_resolutions == want, v.name
    orch._publish_sibling_resolutions(None)
    assert all(v._sibling_resolutions is None for v in _composing(orch))


def test_the_python_validator_composes_the_published_sibling(repo, monkeypatch):
    """Judged through the Python validator: the buffer it builds for a
    unit carries the accepted sibling's text in place of the sibling's
    block, as the C validator's does."""
    text = ("x = 0\n<<<<<<< HEAD\na = 1\n=======\na = 2\n>>>>>>> tip\n"
            "def f():\n    return 1\n")
    side = lambda label: ConflictSide(label=label, text=text)  # noqa: E731
    unit = ConflictUnit(
        session_id="s", step_index=1, path="app.py", language="python",
        unit_id="app.py:6:8", base=side(SIDE_LABEL_BASE),
        current=side(SIDE_LABEL_CURRENT_UPSTREAM),
        replayed=side(SIDE_LABEL_REPLAYED), original_worktree_text=text,
        marker_span=(6, 8))
    cand = CandidateResolution(
        candidate_id="c", unit_id=unit.unit_id, model_name="structural",
        prompt_version="v1", resolved_text="def f():\n    return 2\n",
        provenance="deterministic_structural")
    seen: list = []
    real = parsers.splice_all_resolutions_with_ranges

    def spy(original, pairs):
        seen.append(list(pairs))
        return real(original, pairs)

    monkeypatch.setattr(parsers, "splice_all_resolutions_with_ranges", spy)
    v = next(v for v in _composing(_orch(repo)) if v.name == "python_syntax")
    v.set_sibling_resolutions("app.py", {(2, 6): "a = 9\n"})
    v.verify(VerificationContext(unit=unit, candidate=cand,
                                 config=ValidationConfig()))
    assert seen, "the Python validator built no composed buffer"
    assert ((2, 6), "a = 9\n") in seen[0]
    assert (6, 8) in [span for span, _ in seen[0]]
