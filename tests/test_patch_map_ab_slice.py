"""P11's adversarial A/B slice: the draft's bucket table, every shape
run BASELINE (the WHOLE layer off — the coarse kill switch, P21's
consolidated semantics) vs the DEFAULT-ON layer, looking for
REGRESSIONS - the layer's outcome must never be worse than the
baseline outcome.

Buckets carry a THREE-WAY expectation:
- "rescued":   the baseline escalates; the transport succeeds with
               ZERO model calls (the rescue did the work);
- "fallback":  both runs escalate identically (the whole-commit rule
               or the support gate fell through, the resolver took it);
- "clean":     both runs succeed (git merged cleanly - the control
               proving the default-on plumbing changes nothing).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.candidate_ref import run_candidate_rebase
from capybase.config import Config
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git


class FailingClient:
    """The resolver always fails: the baseline escalates on EVERY
    conflict - any flag-on success is provenly the rescue's."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens,
                 json_mode):
        self.calls += 1
        return LLMResponse(text=json.dumps(
            {"resolved_text": "    x\n<<<<<<< still\n"}))


def _config(repo: Path) -> Config:
    cfg = Config()
    cfg.model.model = "fake"
    cfg.tests.required = True
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    cfg.future.enable_source_portfolio = False
    cfg.features.structural_resolution = False
    return cfg


# the multi-hunk shapes: 40 lines, independent changes at 5 and 35
_MULTI_BASE = "".join(f"line{i}\n" for i in range(1, 41))
_MULTI_FEAT = "".join(
    ("CHANGED5\n" if i == 5 else
     "CHANGED35\n" if i == 35 else f"line{i}\n") for i in range(1, 41))

# (bucket, S, S', T, expectation, binary)
_BUCKETS = [
    ("adjacent-delete-rescue",
     "a\nb\nc\nd\ne\n",
     "a\nb\nC2\nd\ne\n",
     "a\nc\nd\ne\n",
     "rescued", False),
    ("non-adjacent-target-insert-clean-control",
     "a\nb\nc\nd\ne\n",
     "a\nb\nC2\nd\ne\n",
     "top\na\nb\nc\nd\ne\nBOTTOM\n",
     "clean", False),
    ("value-conflict-same-line",
     "header\nvalue = 0\nfooter\n",
     "header\nvalue = 111\nfooter\n",
     "header\nvalue = 222\nfooter\n",
     "fallback", False),
    ("insert-vs-insert-same-slot",
     "a\nb\nc\n",
     "a\nb\nfeat()\nc\n",
     "a\nb\nupstream()\nc\n",
     "fallback", False),
    ("delete-vs-edit-adjacent",
     "a\nb\nc\nd\ne\n",
     "a\nc\nd\ne\n",
     # main REWRITES the line feat deletes: the doomed line does not
     # survive -> the anchors bracket [B2] -> BLOCKED (the draft's
     # delete-vs-edit bucket)
     "a\nB2\nc\nd\ne\n",
     "fallback", False),
    ("multi-hunk-independent",
     _MULTI_BASE, _MULTI_FEAT, _MULTI_BASE,
     "clean", False),  # T == S: git replays cleanly, no conflict
    ("duplicate-anchor-lines-adjacent",
     "x = 1\nx = 1\nmidx = 1\nTAIL\n",
     "x = 1\nx = 1\nmidx = 1\nNEW\nTAIL\n",
     "x = 1\nx = 1\nmidx = 1\nTAIL-CHANGED\n",
     "fallback", False),
    ("one-sided-eof-insert",
     "a\nb\nlast\n",
     "a\nb\nlast\nNEW\n",
     "a\nb\nlast-changed\n",
     "fallback", False),
    ("binary-conflict",
     "B0", "B1", "B2",
     "fallback", True),
]


def _bucket_repo(tmp_path: Path, name: str, base: str, feat: str,
                 main: str, binary: bool) -> Path:
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    writer = (lambda p, data: p.write_bytes(data.encode())) if binary \
        else (lambda p, data: p.write_text(data))
    writer(repo / "f", base)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S")
    git(repo, "checkout", "-q", "-b", "feat")
    writer(repo / "f", feat)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "S'")
    git(repo, "checkout", "-q", "main")
    if main != base:
        writer(repo / "f", main)
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "T")
    git(repo, "checkout", "-q", "feat")
    return repo


def _run(repo: Path, client, *, transport: bool):
    """transport=False pins the COARSE kill switch (the whole layer
    off — the true baseline, P21's consolidated semantics);
    transport=True runs the pure DEFAULTS (every knob absent — the
    corpus-scale evaluation's intended configuration). All three env
    knobs are normalized, so an ambient export cannot contaminate
    either arm."""
    import os

    keys = ("CAPYBASE_PATCH_MAP", "CAPYBASE_PATCH_MAP_TRANSPORT",
            "CAPYBASE_PATCH_MAP_DUP")
    old = {k: os.environ.get(k) for k in keys}
    try:
        for k in keys:
            os.environ.pop(k, None)
        if not transport:
            os.environ["CAPYBASE_PATCH_MAP"] = "0"
        report = run_candidate_rebase(
            _config(repo), repo, "main",
            resolution_engine=ResolutionEngine(_config(repo).model,
                                               client=client))
    finally:
        for k, v in old.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    return report


@pytest.mark.parametrize(
    "name,base,feat,main,expectation,binary", _BUCKETS,
    ids=[b[0] for b in _BUCKETS])
def test_ab_bucket(tmp_path, name, base, feat, main, expectation, binary):
    repo = _bucket_repo(tmp_path, name, base, feat, main, binary)
    baseline = _run(repo, FailingClient(), transport=False)
    git(repo, "checkout", "-q", "feat")
    git(repo, "reset", "-q", "--hard", "feat")
    client = FailingClient()
    transport = _run(repo, client, transport=True)

    if expectation == "rescued":
        assert not baseline.would_succeed, name
        assert transport.would_succeed, f"{name}: {transport.summary()}"
        assert client.calls == 0, name  # the rescue did the work
    elif expectation == "clean":
        assert baseline.would_succeed, name
        assert transport.would_succeed, name
        assert client.calls == 0, name  # git handled it; nothing drawn
    else:  # fallback: the A/B outcomes are IDENTICAL — the resolver's
        # own deterministic successes apply equally to both runs
        assert baseline.would_succeed == transport.would_succeed, name
