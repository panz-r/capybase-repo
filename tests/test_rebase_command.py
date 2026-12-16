"""End-to-end tests for the ``capybase rebase`` command — the entry point that
owns the entire rebase process.

Unlike ``run`` (which assumes the user already started the rebase and stopped on
a conflict), ``rebase`` starts the rebase itself, drives the existing
resolve → test → continue loop, and (by default) aborts on escalation so the
repo returns to its original HEAD. These tests exercise that start→run→finish
(or start→escalate→abort) lifecycle against real temp git repos with a fake LLM.

The fixtures (``py_repo_before_rebase``, ``py_repo_clean_rebase``) leave the
repo on the feature branch with a clean worktree, BEFORE any rebase — so capybase
owns the start. The Rust test builds its own before-rebase crate inline.
"""

from __future__ import annotations

import json
import shutil

import pytest

from capybase.adapters.llm_openai import LLMResponse
from capybase.config import Config
from capybase.git_backend import GitError
from capybase.orchestrator import Orchestrator
from capybase.resolution_engine import ResolutionEngine

from tests.conftest import git

rustc = shutil.which("rustc")
skip_no_rustc = pytest.mark.skipif(rustc is None, reason="rustc not installed")


# ---------------------------------------------------------------------------
# Test helpers (mirror test_orchestrator.py / test_rust_end_to_end.py).
# ---------------------------------------------------------------------------


class CyclingClient:
    """Returns canned responses in order, then repeats the last."""

    def __init__(self, responses: list[str]):
        self.responses = list(responses)

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        if len(self.responses) > 1:
            return LLMResponse(text=self.responses.pop(0))
        return LLMResponse(text=self.responses[0])


class FailingClient:
    """Always returns a leaked-marker resolution → the verifier hard-rejects it,
    exhausting the retry budget and forcing an escalation."""

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        return LLMResponse(
            text=json.dumps({"resolved_text": "    x\n<<<<<<< still\n"})
        )


def _config(repo, *, tests_required: bool = True) -> Config:
    """A config with the test gate set to `true` (always exits 0)."""
    cfg = Config()
    cfg.model.model = "fake"
    cfg.model.samples = 1  # hermetic: script exact fake-client responses
    cfg.model.enable_self_consistency = False
    cfg.tests.required = tests_required
    cfg.tests.pre_continue = "true"
    cfg.tests.final = "true"
    # The fixture's conflict is a same-target value conflict the source
    # portfolio now resolves deterministically (current's value — the
    # value-resolution policy). These tests exercise the ESCALATION and
    # client-merge paths, so disable the deterministic layers to let the
    # scripted fake client decide the outcome.
    cfg.future.enable_source_portfolio = False
    # Per-unit syntax validators false-fail on the fake client's partial snippets;
    # disable in the hermetic loop-mechanics tests (the validators have dedicated
    # tests with complete code).
    cfg.validation.enable_per_unit_syntax_check = False
    return cfg


def _payload(text: str) -> str:
    return json.dumps(
        {"resolved_text": text, "explanation": "merge", "self_reported_confidence": 0.8}
    )


def _journal_events(orch: Orchestrator) -> list[dict]:
    """Read the session journal as a list of {event_type, payload} dicts."""
    events = []
    for line in orch.paths.journal.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            d = json.loads(line)
            events.append({"event_type": d["event_type"], "payload": d.get("payload", {})})
    return events


# ---------------------------------------------------------------------------
# Happy path: rebase starts, conflict resolves, rebase finishes.
# ---------------------------------------------------------------------------


def test_rebase_resolves_and_finishes(py_repo_before_rebase):
    """``rebase`` starts the rebase, resolves the conflict, and finishes."""
    repo = py_repo_before_rebase["repo"]
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    merged_block = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload(merged_block)])
    )
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.rebase("main")
    # Rebase completed cleanly — no escalation.
    assert not result.escalated, result.reason
    # No conflict markers in the resolved file.
    assert "<<<<<<<" not in (repo / "app.py").read_text()
    # Rebase is no longer in progress.
    assert not _rebase_in_progress(repo)
    # HEAD advanced (rebased onto main), not the original feat tip.
    assert git(repo, "rev-parse", "HEAD").stdout.strip() != start_head
    # The session completed event was journaled.
    types = [e["event_type"] for e in _journal_events(orch)]
    assert "rebase_requested" in types
    assert "rebase_started" in types
    assert "session_completed" in types
    # A user-visible backup branch was created at the pre-rebase HEAD, so the
    # result can be rolled back. It carries the pre-rebase OID. (The journal
    # stores the full refname; list_backup_refs returns short names.)
    backups = orch.git.list_backup_refs()
    assert backups, "expected a backup branch after rebase"
    started = next(e for e in _journal_events(orch) if e["event_type"] == "rebase_started")
    backup_short = started["payload"]["backup_ref"][len("refs/heads/"):]
    assert backup_short in backups
    assert git(repo, "rev-parse", backups[0]).stdout.strip() == start_head


def test_rebase_clean_no_conflict(py_repo_clean_rebase):
    """A rebase with no conflict starts and finishes immediately."""
    repo = py_repo_clean_rebase
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    # No client needed — the rebase never hits a conflict, so the LLM is never
    # called. A failing client would surface a "never called" only if a conflict
    # appeared, which it must not.
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.rebase("main")
    assert not result.escalated, result.reason
    assert not _rebase_in_progress(repo)
    # feat's commits are now rebased onto main: HEAD advanced.
    assert git(repo, "rev-parse", "HEAD").stdout.strip() != start_head
    log = git(repo, "log", "--oneline").stdout
    assert "add b" in log and "add c" in log


# ---------------------------------------------------------------------------
# Escalation + abort-on-escalation (the default).
# ---------------------------------------------------------------------------


def test_rebase_aborts_on_escalation(py_repo_before_rebase):
    """On escalation with the default ``abort_on_escalation``, the rebase is
    aborted and the repo returns to its original HEAD."""
    repo = py_repo_before_rebase["repo"]
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.rebase("main")
    # The conflict couldn't be resolved → escalated.
    assert result.escalated
    # abort_on_escalation is the default: the rebase was rolled back.
    assert not _rebase_in_progress(repo)
    # The repo is back at its original HEAD.
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == start_head
    # The abort was journaled.
    types = [e["event_type"] for e in _journal_events(orch)]
    assert "rebase_aborted" in types
    # The backup branch still exists (not auto-deleted) and points at the
    # pre-rebase HEAD, so the user can reset to it.
    aborted = next(e for e in _journal_events(orch) if e["event_type"] == "rebase_aborted")
    backup_short = aborted["payload"]["backup_ref"][len("refs/heads/"):]
    assert backup_short in orch.git.list_backup_refs()
    assert git(repo, "rev-parse", backup_short).stdout.strip() == start_head


def test_rebase_no_abort_preserves_stop(py_repo_before_rebase):
    """With ``abort_on_escalation=False``, the rebase is left stopped."""
    repo = py_repo_before_rebase["repo"]
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.rebase("main", abort_on_escalation=False)
    assert result.escalated
    # The rebase is still in progress (left stopped at the conflict).
    assert _rebase_in_progress(repo)
    # HEAD is NOT the original (the rebase moved it before stopping).
    assert git(repo, "rev-parse", "HEAD").stdout.strip() != start_head
    # Conflict markers are still in the worktree.
    assert "<<<<<<<" in (repo / "app.py").read_text()
    # A review bundle was written for manual inspection.
    assert (orch.paths.final / "review-bundle.md").exists()
    # No abort event.
    types = [e["event_type"] for e in _journal_events(orch)]
    assert "rebase_aborted" not in types
    # Clean up the stopped rebase so the tmp repo is tidy.
    git(repo, "rebase", "--abort", check=False)


# ---------------------------------------------------------------------------
# Interruption safety: a SIGTERM mid-rebase aborts cleanly (no orphaned rebase).
# ---------------------------------------------------------------------------


def test_rebase_interrupt_aborts_cleanly(py_repo_before_rebase):
    """An interruption during run() aborts the in-progress rebase and returns
    the repo to its start, rather than leaving a stopped rebase behind.

    The interrupt is a RuntimeError raised from run() itself (as the SIGTERM
    handler produces — it raises between bytecodes in the main thread, NOT from
    inside complete(), so the resolution engine's request-failure catch doesn't
    swallow it). We monkeypatch run() to raise, exercising the real
    abort-on-interrupt try/except.
    """
    repo = py_repo_before_rebase["repo"]
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    engine = ResolutionEngine(_config(repo).model, client=CyclingClient([]))
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    # Force run() to raise mid-rebase, as the SIGTERM handler would (Interrupted
    # is a BaseException so the LLM retry wrapper can't swallow it).
    def boom():
        from capybase.adapters.llm_openai import Interrupted
        raise Interrupted("capybase interrupted by signal 15")
    orch.run = boom  # type: ignore[method-assign]
    # The interrupt propagates; the rebase path catches it, aborts the
    # in-progress rebase, journals the abort, and re-raises. Interrupted is a
    # BaseException, so assert on BaseException.
    with pytest.raises(BaseException, match="interrupted by signal"):
        orch.rebase("main")
    # CRITICAL: the rebase was aborted, not left stopped.
    assert not _rebase_in_progress(repo), "rebase should have been aborted on interrupt"
    # The repo is back at its original HEAD (the abort rolled back).
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == start_head
    # The abort was journaled.
    types = [e["event_type"] for e in _journal_events(orch)]
    assert "rebase_aborted" in types
    aborted = next(e for e in _journal_events(orch) if e["event_type"] == "rebase_aborted")
    assert "interrupted" in aborted["payload"]["reason"]


def test_rebase_sigterm_handler_converts_signal(py_repo_before_rebase, monkeypatch):
    """The SIGTERM handler installed by rebase() converts the signal into a
    RuntimeError that flows to the abort path. Verified by capturing the handler
    registration rather than timing a real signal (racy with the fast fake)."""
    import signal as _sig

    repo = py_repo_before_rebase["repo"]
    installed: list[object] = []
    real_signal = _sig.signal

    def spy_signal(sig, handler):
        # Store the handler ARGUMENT (the callable we installed), not the
        # return value (Python 3.14 returns a Handlers enum, not callable).
        if int(sig) in (int(_sig.SIGTERM), int(getattr(_sig, "SIGHUP", _sig.SIGTERM))):
            installed.append(handler)
        return real_signal(sig, handler)

    monkeypatch.setattr(_sig, "signal", spy_signal)
    # run() raises so the handler is observed before rebase() restores defaults.
    engine = ResolutionEngine(_config(repo).model, client=CyclingClient([]))
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    orch.run = lambda: (_ for _ in ()).throw(RuntimeError("boom"))  # type: ignore[method-assign]
    with pytest.raises(RuntimeError):
        orch.rebase("main")
    assert installed, "rebase() must install a SIGTERM/SIGHUP handler"
    # The handler raises Interrupted (a BaseException) — converts the signal to
    # an exception that the LLM retry wrapper can't swallow.
    from capybase.adapters.llm_openai import Interrupted
    with pytest.raises(Interrupted, match="interrupted by signal"):
        installed[0](_sig.SIGTERM, None)


# ---------------------------------------------------------------------------
# Worktree preflight + autostash.
# ---------------------------------------------------------------------------


def test_rebase_refuses_dirty_worktree(py_repo_before_rebase):
    """A dirty worktree (no --autostash) raises GitError before any rebase."""
    repo = py_repo_before_rebase["repo"]
    # Introduce an uncommitted change.
    (repo / "app.py").write_text("def greet():\n    return 'dirty'\n")
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    engine = ResolutionEngine(_config(repo).model, client=CyclingClient([]))
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    with pytest.raises(GitError, match="working tree is dirty"):
        orch.rebase("main")
    # Nothing happened: no rebase started, HEAD unchanged.
    assert not _rebase_in_progress(repo)
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == start_head


def test_rebase_refuses_a_c_replay_with_no_compile_command(repo):
    """The replay touches a C source and no compile command stands. The
    whole-file gate refuses such a file when it conflicts; the preflight
    refuses the whole run first — a GitError before any rebase starts,
    with HEAD and the branch list untouched."""
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "src").mkdir()
    (repo / "src" / "main.c").write_text("int main(void) { return 0; }\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "add the source")
    git(repo, "checkout", "-q", "main")
    (repo / "a.txt").write_text("b\n")
    git(repo, "commit", "-q", "-am", "advance main")
    git(repo, "checkout", "-q", "feat")
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    with pytest.raises(GitError, match="no compile command"):
        orch.rebase("main")
    assert not _rebase_in_progress(repo)
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == start_head
    assert not orch.git.list_backup_refs()
    types = [e["event_type"] for e in _journal_events(orch)]
    assert "rebase_start_failed" in types
    assert "rebase_started" not in types


def _c_conflict_repo(repo: Path) -> Path:
    """A repo stopped at a rebase conflict over a C source (both sides
    edited ``src/main.c``)."""
    (repo / "a.txt").write_text("a\n")
    (repo / "src").mkdir()
    (repo / "src" / "main.c").write_text("int value(void) { return 1; }\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "src" / "main.c").write_text("int value(void) { return 2; }\n")
    git(repo, "commit", "-q", "-am", "feat edits it")
    git(repo, "checkout", "-q", "main")
    (repo / "src" / "main.c").write_text("int value(void) { return 3; }\n")
    git(repo, "commit", "-q", "-am", "main edits it")
    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected a rebase conflict"
    return repo


class _CountingClient:
    """A fake client that records every call and merges both sides."""

    def __init__(self):
        self.calls = 0

    def complete(self, messages, *, model, temperature, max_tokens, json_mode):
        self.calls += 1
        return LLMResponse(text=_payload("int value(void) { return 2 + 3; }\n"))


def test_run_refuses_an_unmerged_c_file_with_no_compile_command(repo):
    """The run entry's form of the rebase preflight's compile-command
    check. An unmerged C source with no build command and no compile
    database is refused by the whole-file gate whatever the resolver
    writes into it, so the run refuses before the first model call and
    leaves the stopped rebase exactly as it found it."""
    repo = _c_conflict_repo(repo)
    client = _CountingClient()
    engine = ResolutionEngine(_config(repo).model, client=client)
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.run()
    assert result.escalated
    assert "no compile command" in result.reason
    assert "src/main.c" in result.reason
    assert client.calls == 0, "no model call: nothing it writes can pass the gate"
    refused = [e["payload"] for e in _journal_events(orch)
               if e["event_type"] == "run_refused"]
    assert refused and refused[0]["paths"] == ["src/main.c"]
    # the conflict is untouched: still stopped, still marked
    assert _rebase_in_progress(repo)
    assert "<<<<<<<" in (repo / "src" / "main.c").read_text()


def test_the_run_refusal_ends_with_a_review_bundle(repo):
    """The refusal ends the session the way an escalation does, and every
    other escalation leaves a review bundle for the human. This one ended
    with a journal line and a warning, and nothing under final/. The
    refusal a page above it in the same function — no rebase in
    progress — writes the bundle and names its path in the warning; the
    compile-command refusal does the same."""
    repo = _c_conflict_repo(repo)
    said: list[str] = []
    client = _CountingClient()
    engine = ResolutionEngine(_config(repo).model, client=client)
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda msg, *_a, **_k: said.append(str(msg)),
    )
    result = orch.run()
    assert result.escalated
    assert client.calls == 0
    bundle = orch.paths.final / "review-bundle.md"
    assert bundle.is_file()
    assert "no compile command" in bundle.read_text()
    note = next(m for m in said if "review bundle" in m)
    assert str(bundle) in note and "src/main.c" in note
    assert _rebase_in_progress(repo)


def test_run_refuses_the_stop_where_the_c_file_appears(repo):
    """A rebase started outside capybase meets its files one stop at a
    time: the first stop is a Python conflict, the second a C source
    with no compile command. The first stop resolves as before; the
    second is refused before any model call — the check runs at every
    stop, not once at the start."""
    (repo / "src").mkdir()
    (repo / "app.py").write_text("def greet():\n    return 'hello'\n")
    (repo / "src" / "main.c").write_text("int value(void) { return 1; }\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "init")
    git(repo, "checkout", "-q", "-b", "feat")
    (repo / "app.py").write_text("def greet():\n    return 'howdy'\n")
    git(repo, "commit", "-q", "-am", "feat edits the python file")
    (repo / "src" / "main.c").write_text("int value(void) { return 2; }\n")
    git(repo, "commit", "-q", "-am", "feat edits the C file")
    git(repo, "checkout", "-q", "main")
    (repo / "app.py").write_text("def greet():\n    return 'hi'\n")
    git(repo, "commit", "-q", "-am", "main edits the python file")
    (repo / "src" / "main.c").write_text("int value(void) { return 3; }\n")
    git(repo, "commit", "-q", "-am", "main edits the C file")
    git(repo, "checkout", "-q", "feat")
    r = git(repo, "rebase", "main", check=False)
    assert r.returncode != 0, "expected a rebase conflict"
    assert "<<<<<<<" in (repo / "app.py").read_text(), "the first stop is Python"

    class _Client:
        def __init__(self):
            self.calls = 0
            self.saw_the_c_file = False

        def complete(self, messages, *, model, temperature, max_tokens, json_mode):
            self.calls += 1
            self.saw_the_c_file |= "main.c" in str(messages)
            return LLMResponse(text=_payload("    return 'hi' + 'howdy'"))

    client = _Client()
    engine = ResolutionEngine(_config(repo).model, client=client)
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.run()
    assert result.escalated
    assert "no compile command" in result.reason
    # the Python stop was resolved through the model; the C stop never
    # reached it
    assert client.calls >= 1
    assert not client.saw_the_c_file
    refused = [e["payload"] for e in _journal_events(orch)
               if e["event_type"] == "run_refused"]
    assert refused and refused[0]["paths"] == ["src/main.c"]
    assert "<<<<<<<" not in (repo / "app.py").read_text()
    assert "<<<<<<<" in (repo / "src" / "main.c").read_text()
    assert _rebase_in_progress(repo)


def test_run_proceeds_once_a_compile_command_stands(repo):
    """The same conflict with the repository's compile command configured:
    the refusal lifts and the run proceeds — the model is called, and
    the file is judged by the build."""
    if shutil.which("gcc") is None:
        pytest.skip("gcc not installed")
    repo = _c_conflict_repo(repo)
    cfg = _config(repo)
    cfg.tests.pre_continue = "gcc -fsyntax-only src/main.c"
    client = _CountingClient()
    engine = ResolutionEngine(cfg.model, client=client)
    orch = Orchestrator(
        cfg, repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.run()
    assert client.calls > 0, "the run must proceed past the refusal"
    assert "run_refused" not in [e["event_type"] for e in _journal_events(orch)]
    assert not result.escalated, result.reason
    assert "<<<<<<<" not in (repo / "src" / "main.c").read_text()


def test_run_refusal_never_meets_a_python_conflict(conflicted_repo):
    """A Python conflict never meets the check: no C/C++ file is
    unmerged, so the run is untouched by it and resolves as before."""
    repo = conflicted_repo["repo"]
    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload("    return 'hi' + 'howdy'")]))
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.run()
    assert not result.escalated, result.reason
    assert "run_refused" not in [e["event_type"] for e in _journal_events(orch)]


def test_rebase_autostash_allows_dirty(py_repo_before_rebase):
    """--autostash stashes dirty changes, proceeds, and re-applies them."""
    repo = py_repo_before_rebase["repo"]
    merged_block = py_repo_before_rebase["merged_block"]
    # Dirty change: a TRACKED modification (RR20-38 EVOLVED: the old
    # fixture used an UNTRACKED file on the false belief that
    # --autostash stashes untracked content — git's autostash stashes
    # tracked modifications only, and preflight now BLOCKS untracked
    # presence under --autostash, the exact mid-flight collision
    # class). The law under test — dirty tree proceeds, the change is
    # re-applied — rides a tracked edit.
    (repo / "app.py").write_text(
        (repo / "app.py").read_text() + "# uncommitted tweak\n")
    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload(merged_block)])
    )
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    result = orch.rebase("main", autostash=True)
    # The rebase proceeded and resolved.
    assert not result.escalated, result.reason
    assert not _rebase_in_progress(repo)
    # The dirty change was re-applied after the rebase.
    assert "# uncommitted tweak" in (repo / "app.py").read_text()


# ---------------------------------------------------------------------------
# Recovery ref + journal provenance.
# ---------------------------------------------------------------------------


def test_rebase_records_start_ref(py_repo_before_rebase):
    """The pre-rebase HEAD is recorded as a recovery ref before the rebase."""
    repo = py_repo_before_rebase["repo"]
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    merged_block = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload(merged_block)])
    )
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    orch.rebase("main")
    ref = f"refs/rebase-agent/{orch.session_id}/start"
    ref_oid = git(repo, "rev-parse", "--verify", "--quiet", ref).stdout.strip()
    assert ref_oid == start_head, "start ref must point at the pre-rebase HEAD"


def test_rebase_start_failure_raises(py_repo_clean_rebase):
    """A bad rebase target raises GitError (not a silent escalation)."""
    repo = py_repo_clean_rebase
    engine = ResolutionEngine(_config(repo).model, client=FailingClient())
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    # A nonexistent branch: git rebase fails immediately (no conflict stop).
    with pytest.raises(GitError, match="rebase"):
        orch.rebase("does-not-exist")
    # No rebase was left in progress.
    assert not _rebase_in_progress(repo)


# ---------------------------------------------------------------------------
# Rust: the real-crate compile-checked path, owned start-to-finish by rebase.
# ---------------------------------------------------------------------------



def _rebase_in_progress(repo) -> bool:
    """True if a rebase is currently in progress in ``repo``."""
    r = git(repo, "rev-parse", "--git-path", "rebase-merge")
    if r.returncode == 0 and (repo / r.stdout.strip()).exists():
        return True
    r = git(repo, "rev-parse", "--git-path", "rebase-apply")
    return r.returncode == 0 and (repo / r.stdout.strip()).exists()


def test_rr_f41_completed_escalation_rolls_the_branch_back(
        py_repo_before_rebase, monkeypatch):
    """RR-F-41: a POST-COMPLETION audit escalation (the resurrection scan /
    cross-commit guardian run AFTER git finalized the rebase — the branch
    ref moved, .git/rebase-merge gone) hit rebase()'s old guard
    `... and rebase_in_progress()`, which is False exactly then: the
    rollback was skipped entirely and the forbidden merged commit stayed
    checked out on the user's branch (--in-place mode; candidate mode
    isolates its scratch repo). The completed state now resets --hard to
    the backup ref — the clean-rebase fast path's own rollback, mirrored."""
    from capybase.orchestrator import StepResult
    repo = py_repo_before_rebase["repo"]
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    merged_block = py_repo_before_rebase["merged_block"]
    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload(merged_block)]))
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    # The conflict resolves, the rebase COMPLETES through run()'s loop,
    # and the post-completion resurrection scan escalates (the stop
    # policy) — after .git/rebase-merge is gone.
    monkeypatch.setattr(
        orch, "_run_resurrection_on_completion",
        lambda: StepResult(step_index=1, escalated=True,
                           reason="suspected silent resurrection"))
    result = orch.rebase("main")
    assert result.escalated
    assert result.continued is False     # the rebase did NOT stand
    assert not _rebase_in_progress(repo) # git had already finalized
    # The branch is back at the pre-rebase HEAD (the completed-state
    # rollback fired; the old code left the rebased tip checked out).
    assert git(repo, "rev-parse", "HEAD").stdout.strip() == start_head
    types = [e["event_type"] for e in _journal_events(orch)]
    assert "rebase_aborted" in types


def test_clean_rebase_escalation_respects_abort_flag(
        py_repo_clean_rebase, monkeypatch):
    """The clean-rebase fast path's escalation rollback answers to
    ``abort_on_escalation`` the same escalation at its twin does: the
    flag's documented contract for False is that the rebase is left
    standing so the user can inspect the review bundle — the conflict
    path's completed state stands, and this path must not reset it
    behind the user's back. With the flag False the completed rebase
    keeps the rebased tip and the escalation is journaled on its own
    event; with the default the rollback fires as before."""
    from capybase.orchestrator import StepResult
    repo = py_repo_clean_rebase
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload("x\n")]))
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *_a, **_k: None,
    )
    # a clean rebase whose resurrection scan escalates (the stop policy)
    monkeypatch.setattr(orch, "_resurrection_scan", lambda **kw: [object()])
    monkeypatch.setattr(
        orch, "_handle_resurrections",
        lambda findings, *, start_oid, backup_ref: StepResult(
            step_index=1, escalated=True,
            reason="suspected silent resurrection"))
    result = orch.rebase("main", abort_on_escalation=False)
    assert result.escalated
    # the completed rebase STANDS: the branch keeps the rebased tip
    assert git(repo, "rev-parse", "HEAD").stdout.strip() != start_head
    assert not _rebase_in_progress(repo)
    types = [e["event_type"] for e in _journal_events(orch)]
    assert "escalated" in types
    assert "rebase_aborted" not in types


def test_clean_rebase_stop_texts_name_the_reset(py_repo_clean_rebase,
                                                monkeypatch):
    """The resurrection stop arm answers a state git has already finalized:
    the clean-rebase fast path and run()'s completion scan both call it with
    .git/rebase-merge gone (the rebase completed, the branch stands at the
    rebased tip). Telling the operator `git rebase --continue` there gets
    git's "No rebase in progress" refusal, and no text named the reset that
    undoes the shipped result. With the completed rebase left standing
    (abort_on_escalation=False), both texts the operator reads — the review
    bundle's resume hint and the stop message — must name
    `git reset --hard` against the backup ref and must not send the user to
    `git rebase --continue`."""
    from capybase.merge_intent import ResurrectedBlock
    from capybase.resurrection import ResurrectionFinding
    repo = py_repo_clean_rebase
    start_head = git(repo, "rev-parse", "HEAD").stdout.strip()
    engine = ResolutionEngine(
        _config(repo).model, client=CyclingClient([_payload("x\n")]))
    outs: list[str] = []
    orch = Orchestrator(
        _config(repo), repo=str(repo), resolution_engine=engine,
        out=lambda *a, **k: outs.append("".join(str(x) for x in a)),
    )
    # A clean rebase whose resurrection scan flags deleted content coming
    # back. The finding is synthetic data — the scan itself is not under
    # test here; the stop policy is the config default.
    finding = ResurrectionFinding(
        path="c.txt", deleting_commit="cleanup",
        blocks=[ResurrectedBlock(text="c\n", base_span=(0, 1), coverage=1.0,
                                 result_line_count=1, block_line_count=1)])
    monkeypatch.setattr(orch, "_resurrection_scan", lambda **kw: [finding])
    result = orch.rebase("main", abort_on_escalation=False)
    # The completed shape: git finalized the rebase and the state stands.
    assert result.escalated
    assert git(repo, "rev-parse", "HEAD").stdout.strip() != start_head
    assert not _rebase_in_progress(repo)
    started = next(e for e in _journal_events(orch)
                   if e["event_type"] == "rebase_started")
    backup_ref = started["payload"]["backup_ref"]
    # The review bundle's resume hint names the reset, not --continue.
    bundle = orch.paths.final / "review-bundle.md"
    assert bundle.exists()
    resume = next(ln for ln in bundle.read_text(encoding="utf-8").splitlines()
                  if ln.startswith("- **to resume:**"))
    assert "reset --hard" in resume
    assert backup_ref in resume
    assert "rebase --continue" not in resume
    # The operator text names the reset too; the stopped-state sentence,
    # written for a rebase still in progress, is gone.
    joined = "\n".join(outs)
    assert "reset --hard" in joined
    assert "rebase is left stopped" not in joined


def test_failed_adoption_resume_leaves_the_escalation_standing(
        tmp_path, monkeypatch):
    """THE HANDOFF RIDES THE RESUME: the adoption's resume mechanics
    (`rebase --abort`, the branch ref to the trajectory tip, the
    checkout) can fail operationally after the adoption itself landed —
    then the repository still holds a paused, conflicted rebase while
    the branch ref stands at the trajectory's tip. The handoff flag
    tells rebase() to return the adoption as the completed result it
    is; set over a FAILED resume it reports "rebase completed
    (conflicts resolved)" over a worktree that git status shows paused
    in conflict. A stubbed `rebase --abort` that raises after a
    passing adoption must leave the escalation standing — the
    abort-on-escalation rollback is the honest tail (and a second
    failed abort fails loudly), not a completed report."""
    import capybase.orchestrator as _orch_mod
    from capybase.git_backend import GitError
    from capybase.preflight import PreflightCheck, PreflightReport
    from tests.test_series_recovery_seat_s30 import (
        _armed_for_adoption, _events, _result)

    repo, orch, _t1 = _armed_for_adoption(
        tmp_path, "l1Y\nl2\nl3X\nl4\n")
    # The resume's abort fails operationally (lock contention or any
    # git failure — the class the seat's own comment calls
    # operational); every other git call runs for real.
    real_run_raw = orch.git._run_raw

    def failing_abort(args):
        if args == ["rebase", "--abort"]:
            raise GitError("rebase --abort: lock held")
        return real_run_raw(args)

    monkeypatch.setattr(orch.git, "_run_raw", failing_abort)
    # The same stubbed posture as the completed-handoff pin: the seats
    # under test are the recovery tail and the escalation handling,
    # not the resolution loop.
    monkeypatch.setattr(
        _orch_mod, "run_rebase_preflight",
        lambda *a, **k: PreflightReport(
            checks=[PreflightCheck(name="stub", ok=True, blocking=True,
                                   detail="stubbed")]))
    monkeypatch.setattr(orch, "run", lambda: _result())
    res = orch.rebase("upstream", autostash=True, interactive=False)
    # The resume honestly journaled its failure...
    ad = _events(orch, "series_adoption")
    assert ad and ad[0]["outcome"] == "adopted"
    assert ad[0]["resumed"].startswith("resume_mechanics_failed")
    # ...and rebase() does NOT answer completed over the paused
    # worktree: the escalation stands and the rollback aborts the
    # still-paused rebase.
    assert res.escalated
    assert not _rebase_in_progress(repo)
