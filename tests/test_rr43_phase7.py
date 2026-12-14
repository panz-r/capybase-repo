"""Round 43 REVIEW-REPORT-31 pins — phase 7 (P3: RR43-08/RF-891,
RR43-09/RF-892, RR43-10+36+37/RF-881 — the rider batch). Each pin is
RED at HEAD (commit after P2) stash-verified and green after."""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# RR43-08 — the `#` masker's no-space shape
# ---------------------------------------------------------------------------

def test_rr43_08_hash_todo_drive_reads_absent():
    """The old lookahead (?![\\w!\\[]) exempted every NO-SPACE comment
    (#TODO, #type:, #fixme): their words entered winner_idents and a
    loser line whose only new ident was named there classified
    ADOPTED — a winner carrying only `#TODO: wire scheduler_state`
    false-covered the loser's real `if scheduler_state:` line. The
    exclusion shrinks to exactly `#!` (shebang) and `#[` (Rust
    attribute)."""
    from capybase.subsumption_evidence import classify_loser_delta
    winner = "# TODO: wire scheduler_state\n"       # spaced — the control
    winner_ns = "#TODO: wire scheduler_state\n"     # no-space — the bug
    base = "def run():\n    pass\n"
    loser = "def run():\n    if scheduler_state:\n        pass\n"
    for w in (winner, winner_ns):
        d = classify_loser_delta(w, loser, base, language="python",
                                 path="m.py")
        # the loser's real use is NOT adopted by comment-only idents
        adopted = [(l, a, r) for l, a, r in d.adopted]
        assert not any("scheduler_state" in " ".join(a)
                       for _, a, _ in adopted), (w, adopted)


def test_rr43_08_hash_no_space_idents_are_masked():
    from capybase.subsumption_evidence import _code_idents
    idents = _code_idents("#TODO wire scheduler_state #type: x", ("#",))
    assert "scheduler_state" not in idents
    assert "wire" not in idents
    # the spaced form was already masked (RR42-26) — unchanged
    assert "scheduler_state" not in _code_idents(
        "# TODO wire scheduler_state", ("#",))
    # the NON-comment shapes stay unmasked: shebang and Rust attribute
    assert "derive" in _code_idents("#[derive(Debug)]", ("#",))
    assert "usr" in _code_idents("#!/usr/bin/env python", ("#",))


# ---------------------------------------------------------------------------
# RR43-09 — the era note's third carrier is gated
# ---------------------------------------------------------------------------

def test_rr43_09_repair_prompt_carries_the_withholding_law():
    """IC10's withholding gate covered _resolve_prompt_parts and
    retry_prompt_with_trims but NOT build_repair_prompt — the carrier
    where the compiler's fresh real-TU API-mismatch evidence (which IC9
    deliberately surfaces) most needs to overrule the stale-era vote.
    All three carriers now gate."""
    import inspect
    from capybase.resolution_engine import (
        build_repair_prompt, retry_prompt_with_trims)
    src_r = inspect.getsource(build_repair_prompt)
    assert "_era_note_withheld" in src_r, (
        "the repair-prompt carrier must gate the era note")
    # the embedding still exists (the note rides when NOT withheld)
    assert "{_file_era_t}" in src_r
    src_t = inspect.getsource(retry_prompt_with_trims)
    assert "_era_note_withheld" in src_t


# ---------------------------------------------------------------------------
# RR43-10 / RR43-36 / RR43-37 — the decode legs (RF-881)
# ---------------------------------------------------------------------------

def test_rr43_10_hostile_name_audit_completes(tmp_path, monkeypatch):
    """One \\xff\\xfe-byte filename raised UnicodeDecodeError OUT of
    subprocess.run (the RR42-12 fix's raise wraps only rc != 0) and
    the loop died mid-run — out_json never landed. The seat decodes
    errors="replace"."""
    import importlib.util
    import sys
    spec = importlib.util.spec_from_file_location(
        "ahfs_rr43", REPO / "scripts" / "audit_human_fixup_surface.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules["ahfs_rr43"] = m
    spec.loader.exec_module(m)

    class _P:
        returncode = 0
        # RR44-13: the real call is capture-BYTES (no text=True);
        # the hostile name rides raw bytes (b"\xff"), fsdecoded by
        # the callee
        stdout = b"ma\xffin.rs\x00other.rs\x00"
        stderr = ""

    monkeypatch.setattr(subprocess, "run", lambda *a, **k: _P())
    # the fixup_surface helper itself completes over hostile bytes
    vs1, vs2, surf = m.fixup_surface(
        Path("/nonexistent"), "m0" * 20 + "bb", "conflict.c")
    assert "other.rs" in vs1 and "other.rs" in vs2
    # the decode law at the seat itself (this box runs UTF-8 mode,
    # whose lenient text decode hides the crash — the reviewer's probe
    # environment strict-decoded and raised OUT of subprocess.run)
    seat = (REPO / "scripts" / "audit_human_fixup_surface.py").read_text()
    assert 'errors="replace"' in seat


def test_rr43_36_hostile_path_worktree_clean_completes(tmp_path):
    """A linked worktree under a non-UTF-8 path made `capybase clean`
    (the RECOVERY tool) die on UnicodeDecodeError from rev-parse
    --git-common-dir — RR41-15's exact mechanism at its leftover
    seats. All four git seats decode errors="replace"."""
    import sys
    sys.path.insert(0, str(REPO / "src"))
    from capybase import cleanup
    # a linked worktree's rev-parse answers with the MAIN repo's raw
    # absolute path — hostile bytes in it strict-decoded at HEAD. The
    # probe drives the real decode path: the git call is swapped for a
    # command whose stdout CARRIES the hostile bytes.
    real_run = subprocess.run

    def _hostile_run(cmd, **kw):
        kw.pop("timeout", None)
        kw.pop("stdin", None)
        kw.pop("capture_output", None)
        return real_run(
            ["printf", "ma\xff\xffin/.git\n"],
            capture_output=True, **kw)

    monkeypatch_run = None  # noqa: F841 — set below via monkeypatch
    import pytest  # noqa: F401 — available at call time
    cd = None
    import capybase.cleanup as _cl
    _orig = subprocess.run
    subprocess.run = _hostile_run
    try:
        cd = _cl._git_common_dir(tmp_path)
    finally:
        subprocess.run = _orig
    # the probe completes (a Path or None), never a decode crash
    assert cd is None or isinstance(cd, Path)
    # and the git seats carry the decode law (same UTF-8-mode caveat —
    # the source shape is the pin this box can drive): every git output
    # the module reads is path-valued and goes through os.fsdecode — the
    # common dir, the worktree's path, the rebase-state path and the
    # worktree list — and the abort seats read a returncode alone and
    # decode nothing; no git call in the module is a bare subprocess.run
    csrc = (REPO / "src" / "capybase" / "cleanup.py").read_text()
    assert csrc.count("os.fsdecode(") >= 4
    assert "subprocess.run(" not in csrc


def test_rr43_37_hostile_include_returns_false_not_crash(tmp_path):
    """The C syntax compile strict-decoded gcc's output — an include
    dir named with a non-UTF-8 byte raised UnicodeDecodeError from
    subprocess.run, violating the documented contract (any invocation
    failure maps to (False, [...])). The rust twin's RR42-29 fix,
    landed here."""
    import sys
    sys.path.insert(0, str(REPO / "src"))
    from capybase.verification import _ccs_syntax_compile
    # the include NAME itself carries the hostile bytes in argv (gcc
    # echoes include paths RAW in its diagnostics); the dir need not
    # exist — the error output carries the name either way
    bad = str(tmp_path / "d\udcffir")
    r = _ccs_syntax_compile(
        "int main(void) { return 0; }", include_paths=[bad],
        cc_path="gcc", timeout=30)
    assert r is not None
    ok, errs = r
    assert ok is False and isinstance(errs, list)
