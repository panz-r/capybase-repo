"""The git merge-file diff3 adapter."""
from __future__ import annotations


def test_rr17_46_surrogate_bytes_merge_without_crashing():
    """RR17-46 (fails pre-fix): the house reads git content with
    surrogateescape, but merge_file_diff3 wrote the temp files with
    strict utf-8 (UnicodeEncodeError — a ValueError the except never
    caught) AND subprocess text=True strict-decoded git's echoed
    bytes (UnicodeDecodeError). A legacy-encoded file hard-crashed
    the 3-way merge instead of declining/falling back. Both sites
    now round-trip with surrogateescape; UnicodeError joins the
    belt either way."""
    from capybase.adapters.git_diff3 import (
        merge_file_diff3, merge_file_diff3_with_skeleton)
    raw = b"header \x80\xff data"
    t = raw.decode("utf-8", errors="surrogateescape")
    # identical sides: a clean merge, not a crash
    assert merge_file_diff3(t, t, t) == []
    # a genuine conflict parses with the raw bytes preserved
    blocks = merge_file_diff3(
        t, t.replace("data", "X"), t.replace("data", "Y"))
    assert len(blocks) == 1
    assert blocks[0].base == t               # surrogates round-tripped
    # the skeleton variant rides the same law
    assert merge_file_diff3_with_skeleton(
        t, t.replace("data", "X"), t.replace("data", "Y")) is not None


def test_rr20_21_unterminated_block_refused_as_error():
    """RR20-21 (fails pre-fix: the unterminated block appended with the
    file suffix swallowed into `theirs`, presented as a valid
    conflict): truncated merge-file output refuses with the module's
    ERROR signal (None — callers fall back to raw sides). The
    blueprint's `return []` was rejected: an empty block list is the
    CLEAN-MERGE verdict in every caller's contract, and a truncated
    merge reading as conflict-free would skip resolution entirely."""
    from capybase.adapters.git_diff3 import _parse_diff3

    truncated = (
        "<<<<<<< ours\n"
        "our line\n"
        "||||||| base\n"
        "base line\n"
        "=======\n"
        "their line\n"
        "two thousand more lines of non-conflicting suffix...\n"
    )  # no >>>>>>>
    assert _parse_diff3(truncated) is None
    # a well-formed block still parses (control)
    ok = ("<<<<<<< ours\nx\n||||||| b\ny\n=======\nz\n>>>>>>> t\n")
    (blk,) = _parse_diff3(ok)
    assert (blk.ours, blk.base, blk.theirs) == ("x", "y", "z")


def test_rr22_33_merge_file_runs_under_plumbing_env(monkeypatch):
    """RR22-33 CALIBRATED hygiene pin (the env-wiring assert fails
    pre-fix; the behavior asserts are green both sides, honestly
    labeled): git merge-file is repo-independent — the live probe
    with ambient GIT_DIR=.git and cwd=/tmp still merged normally
    (rc 1, a regular conflict), so the report's 'fatal: not a git
    repository' did not reproduce. The fix is the HOUSE LAW: this
    was the codebase's sole git invocation without plumbing_env()
    (GIT_DIR/GIT_WORK_TREE/GIT_INDEX_FILE/GIT_OBJECT_DIRECTORY/
    GIT_PREFIX scrubbed) — now it runs like every other."""
    # (RR52-14 review: the raw GIT_DIR sets' function-local `import os`
    # removed with them)
    import subprocess as sp

    import capybase.adapters.git_diff3 as g3
    from capybase.lookahead import plumbing_env

    captured = {}

    def fake_run(cmd, **kwargs):
        captured.update(kwargs)
        captured["cmd"] = cmd
        # MOVED LAW (RR42-02): real git emits the runner's -L labels
        # on its markers and, under --diff3, the base section; the
        # parser now reads only git's own labeled markers, so the fake
        # speaks git's actual output shape.
        labs = [cmd[k + 1] for k, a in enumerate(cmd) if a == "-L"]

        class _P:
            returncode = 1
            stdout = (f"a\n<<<<<<< {labs[0]}\nX\n||||||| {labs[1]}\nb\n"
                      f"=======\nY\n>>>>>>> {labs[2]}\nc\n").encode()
            stderr = b""
        return _P()

    monkeypatch.setattr(sp, "run", fake_run)
    # RR52-14: the raw set + finally-del destroyed an ambient GIT_DIR;
    # monkeypatch.setenv teardown-RESTORES it (the file's own idiom)
    monkeypatch.setenv("GIT_DIR", ".git")   # ambient hook environment
    g3.merge_file_diff3("a\nb\nc\n", "a\nX\nc\n", "a\nY\nc\n")
    # the invocation carries the scrubbed plumbing environment
    assert "env" in captured
    assert captured["env"] == plumbing_env()
    assert "GIT_DIR" not in captured["env"]
    # behavior control (green both sides): a real merge under an
    # ambient GIT_DIR still produces the diff3 block
    monkeypatch.setenv("GIT_DIR", ".git")
    blocks = g3.merge_file_diff3(
        "a\nb\nc\n", "a\nX\nc\n", "a\nY\nc\n")
    assert blocks and blocks[0].ours == "X"


def test_merge_file_and_is_available_set_stdin_devnull(monkeypatch):
    import subprocess as sp
    from capybase.adapters import git_diff3 as g3

    seen = []

    def fake_run(cmd, **kwargs):
        seen.append((cmd, kwargs))

        class _P:
            returncode = 0
            stdout = b""
            stderr = b""
        return _P()

    monkeypatch.setattr(sp, "run", fake_run)
    assert g3.is_available() is True
    g3._run_merge_file("a\n", "b\n", "c\n", "myers")
    assert len(seen) == 2
    for _cmd, kw in seen:
        assert kw.get("stdin") is sp.DEVNULL


def test_empty_side_stage_sides_uses_shared_runner_for_carriers(monkeypatch):
    """_empty_side_stage_sides delegates to adapters.git_diff3._run_merge_file
    so non-UTF-8 carrier content yields diff3 blocks instead of failing the
    write and degrading to an empty block list."""
    from capybase.orchestrator import Orchestrator

    base = "a\n/* caf\udcff */\nc\n"
    cur = "a\n/* caf\udcff cur */\nc\n"
    rep = "a\n/* caf\udcff rep */\nc\n"

    orch = Orchestrator.__new__(Orchestrator)
    orch.step = 1
    orch.git = object()
    monkeypatch.setattr(
        "capybase.orchestrator._true_stage_sides",
        lambda git, path: ({"current": cur, "replayed": rep}, base),
    )
    res = orch._empty_side_stage_sides("a.c")
    assert res is not None
    _sides, _base, blocks = res
    assert len(blocks) == 1
    assert "\udcff" in blocks[0].base_text

