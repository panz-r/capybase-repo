"""S29-302's two named defect classes, fixed: (b) gate-cwd-relative
../-run diagnostic paths resolve onto tracked repo files (exact-match
only, the safe-direction doctrine); (a) the model-task prompt is
hard-bounded no matter what the cluster carries (the 105-root
HTTP-400 class), with the JSON contract surviving the trim, and the
prompt size journaled on model errors/declines."""

from __future__ import annotations

import json

from capybase.causal_validation import resolve_dotdot_path
from capybase.causal_validation import Diagnostic
from capybase.repair_task import MAX_PROMPT_CHARS, build_repair_prompt

KNOWN = {"src/storage/storage_info.cpp", "src/core/core.cpp",
         "top.cpp"}


def test_dotdot_resolver_exact_hit():
    assert resolve_dotdot_path(
        "../../../src/storage/storage_info.cpp", KNOWN) == \
        "src/storage/storage_info.cpp"
    assert resolve_dotdot_path("../src/core/core.cpp", KNOWN) == \
        "src/core/core.cpp"
    # a plain path passes through untouched
    assert resolve_dotdot_path("top.cpp", KNOWN) == "top.cpp"
    assert resolve_dotdot_path(None, KNOWN) is None


def test_dotdot_resolver_declines_the_guess():
    """No exact known-file hit after consuming the chain -> the
    ORIGINAL stands (conservative: never a suffix guess)."""
    p = "../../../src/storage/UNKNOWN.cpp"
    assert resolve_dotdot_path(p, KNOWN) == p
    p2 = "../../etc/passwd"
    assert resolve_dotdot_path(p2, KNOWN) == p2
    assert resolve_dotdot_path("../../../", KNOWN) == "../../../"


def test_dotdot_resolver_windows_separators():
    assert resolve_dotdot_path(
        "..\\..\\src\\core\\core.cpp", KNOWN) == "src/core/core.cpp"


# --- the prompt bound --------------------------------------------------------


def _cluster_with_huge_snippet():
    from capybase.repair_graph import ClusterFile, RepairCluster, \
        CandidateEdit
    huge = "x = 1\n" * 40_000
    return RepairCluster(
        diagnostic="D0:a.py:x", symbols=("x",),
        edits=(CandidateEdit(id="a.py:1-1", file="a.py", span=(1, 1),
                             before="x = 1", after="x = 2"),),
        obligations=(), residuals=(),
        files=(ClusterFile(path="a.py", why=("OCCURS_IN",),
                           snippet=huge),),
        context_chars=len(huge), capped=True)


def test_the_prompt_is_hard_bounded():
    diag = Diagnostic(tool="py", symbol="x", path="a.py", line=1,
                      message="boom")
    prompt = build_repair_prompt(
        _cluster_with_huge_snippet(), diag,
        rung_note='{"kind": "REPLACE_REGION"} only.')
    assert len(prompt) <= MAX_PROMPT_CHARS
    # the JSON contract (the rung note) SURVIVES the trim
    assert prompt.rstrip().endswith('{"kind": "REPLACE_REGION"} only.')
    # the untrusted-source delimiters stay balanced
    assert prompt.count("<<<UNTRUSTED SOURCE BEGIN") == \
        prompt.count("<<<UNTRUSTED SOURCE END")


def test_normal_prompts_are_untouched():
    from tests.test_cluster_repair import _duckdb
    _apps, cluster, _g, _texts = _duckdb()
    diag = Diagnostic(tool="gcc", symbol="HasDefaultDatabase",
                      path="caller.py", line=4,
                      message="'DatabaseManager' has no member "
                              "'HasDefaultDatabase'?")
    p = build_repair_prompt(cluster, diag)
    assert len(p) < 5000            # nowhere near the bound
    assert "(snippet truncated)" not in p


def test_model_errors_carry_the_prompt_size(tmp_path):
    """The size telemetry: a failing endpoint logs prompt_chars so the
    census can correlate 400s with ask sizes (the S29-302 class)."""
    from tests.test_model_ladder import _RecordingClient, _orch, _shape
    g, cluster, diags, texts, targets = _shape()

    class _400(_RecordingClient):
        def complete(self, messages, *, model, temperature,
                     max_tokens, json_mode):
            import urllib.error
            self.prompts.append(messages[-1]["content"]
                                if messages else "")
            raise urllib.error.HTTPError(
                "url", 400, "Bad Request", None, None)

    client = _400([])
    orch = _orch(tmp_path, client)
    seen = []
    orch.journal.emit = lambda et, p, **k: seen.append(
        (et, dict(p))) if et == "causal_repair_model_error" else None
    apps = orch._causal_model_repair(cluster, g, diags, texts,
                                     targets)
    assert apps == []
    errors = [p for _e, p in seen if "prompt_chars" in p]
    assert errors and all(e["prompt_chars"] > 0 for e in errors)
    assert all(e["rung"] in (3, 4, 5) for e in errors)
