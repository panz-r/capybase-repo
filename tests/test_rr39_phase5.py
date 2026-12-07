"""Round 39 (REVIEW-REPORT-27) Phase 5 — the adapter/dispatch set
(RR39-06/07/08/09/13/14/15), per §6.3's roadmap phase 5.

RR39-06: contains_markers' exact-7 underline exemption rejected
punctuation-bearing titles — a correct docs resolution keeping a
setext heading ("Setup:" over an exactly-7 underline) hard-failed
no_conflict_markers forever while parse_marker_blocks returned 0
blocks on the identical text.

RR39-07: _detect_renames' cross-side conflict replacement stranded the
keeper side's modification — the surviving edit vanished from every
prompt signal (required_units included).

RR39-08: _check_cargo's file-plumbing legs raised OSErrors past the
never-raises belt — the honest checked=False abstain aborted the
verification thread on degenerate paths.

RR39-09: none of the four LSP runners carried stdin=DEVNULL, and the
cargo syntax check ran with timeout=None — a candidate-authored
build.rs reading stdin parks the unbounded run forever.

RR39-13: parse_pytest and the classify dispatch lacked RR34-33's
completion-signal gate — a COMPLETED pytest/cargo failure quoting a
lock phrase ("database is locked", asserted verbatim by sqlite-quorum
tests) burned three full-suite retries and demoted the real
diagnostics.

RR39-14: RR37-31's access-specifier keep matched RAW lines — a bare
`private:` inside a deleted multi-line raw string resurrected as
container shape and re-locked the kept addition.

RR39-15: an out-of-vocabulary comment operation silently no-oped while
the CEGIS loop reported the plan reconciled (RR29-24's law at the
sibling seat).
"""

from __future__ import annotations

import subprocess
from shutil import which as _which

import pytest

import capybase.adapters.abstract_parser  # noqa: F401 — canonical import order
from capybase.adapters.lsp import RustAnalyzerRunner
from capybase.adapters.parsers import contains_markers
from capybase.adapters.structural_diff import compute_structural_diff_3way
from capybase.test_output import classify_test_output, parse_pytest


# ---------------------------------------------------------------------------
# RR39-06 — punctuation-bearing setext titles
# ---------------------------------------------------------------------------

def test_rr39_06_punctuation_titles_are_underlines():
    """A setext heading may carry a trailing colon and parentheticals
    (CommonMark setext/rst section syntax; the underline need not match
    the title's length) — the exact-7 `=======` under such a title is
    an UNDERLINE, never a leftover divider. Pre-fix both probes
    hard-failed no_conflict_markers forever (the S27-10 un-passable
    class) while parse_marker_blocks returned 0 blocks on the identical
    text."""
    assert not contains_markers("Setup:\n=======\n\nBody text here.\n")
    assert not contains_markers("Usage (v2):\n=======")
    # controls: code lines above the divider stay REAL dividers
    assert contains_markers("x = 1\n=======")
    assert contains_markers("foo()\n=======")
    assert contains_markers("a; b\n=======")
    assert contains_markers("k: v\n=======")  # mid-line colon = dict syntax
    # the existing clean-title control and the overline style hold
    assert not contains_markers("Install\n=======")
    assert not contains_markers("=======\nTitle here\n=======\n")


# ---------------------------------------------------------------------------
# RR39-07 — the keeper's modification survives the conflict replacement
# ---------------------------------------------------------------------------

def test_rr39_07_cross_side_conflict_keeps_the_keepers_modification():
    """Left renames foo→bar (same body); right keeps+modifies foo
    (`return 2`) AND copy-adds baz with foo's original body — the
    cross-side conflict replacement used to erase the prior RENAMED
    entry's keeper leg and the drop pass removed the identity pass's
    honest classification: `return 2` appeared in ZERO aligned entries
    and required_units demanded nothing for the keeper."""
    base = "def foo():\n    return 1\n"
    left = "def bar():\n    return 1\n"
    right = "def foo():\n    return 2\n\ndef baz():\n    return 1\n"
    diff = compute_structural_diff_3way(base, left, right, language="python")
    assert diff is not None
    carried = [a for a in diff.aligned
               if any(u and "return 2" in (u.body or "")
                      for u in (a.left, a.right, a.keeper))]
    assert carried, (
        "the keeper's modification must ride an aligned entry "
        "(pre-fix: stranded from every prompt signal)")
    assert "foo" in diff.required_units, (
        "the keeper's version survives the merge — its name is "
        "required (pre-fix: required_units carried only bar/baz)")


def test_rr39_07_rr_n_74_ridealong_control():
    """Control (green both sides, RR-N-74's own shape): the one-sided
    rename whose other side kept+modified the ORIGINAL name carries
    the keeper on the RENAMED entry's other leg."""
    base = "def foo():\n    return 1\n"
    left = ("def foo():\n    return 9\n"
            "def qux():\n    return 1\n")
    right = "def bar():\n    return 1\n"
    diff = compute_structural_diff_3way(base, left, right, language="python")
    assert diff is not None
    carried = [a for a in diff.aligned
               if any(u and "return 9" in (u.body or "")
                      for u in (a.left, a.right,
                                getattr(a, "keeper", None)))]
    assert carried, "RR-N-74's ride-along keeps working"


# ---------------------------------------------------------------------------
# RR39-08 — the never-raises belt at the cargo plumbing
# ---------------------------------------------------------------------------

@pytest.mark.skipif(_which("cargo") is None, reason="cargo not installed")
def test_rr39_08_degenerate_paths_abstain_instead_of_raising(tmp_path):
    """A file where a parent directory should be (mkdir raises
    FileExistsError) and a directory at the target path (read_bytes
    raises IsADirectoryError) both escaped the belt pre-fix — the
    verification thread aborted where the module contract promises an
    honest checked=False abstain."""
    (tmp_path / "blocker").write_text("x")
    (tmp_path / "dirmod.rs").mkdir()
    (tmp_path / "Cargo.toml").write_text(
        "[package]\nname = 'p5'\nversion = '0.1.0'\nedition = '2021'\n")
    runner = RustAnalyzerRunner(cargo_path="cargo")
    d1 = runner.check("fn f() {}", path="blocker/sub/mod.rs",
                      repo_root=str(tmp_path))
    assert d1.checked is False, (
        "file-as-parent abstains (pre-fix: FileExistsError escaped)")
    d2 = runner.check("fn f() {}", path="dirmod.rs", repo_root=str(tmp_path))
    assert d2.checked is False, (
        "directory-as-target abstains (pre-fix: IsADirectoryError escaped)")


# ---------------------------------------------------------------------------
# RR39-09 — the stdin wall at the runner seats
# ---------------------------------------------------------------------------

def test_rr39_09_all_runner_seats_carry_the_stdin_wall():
    """All four runner constructions (pyright, cargo, rust-analyzer,
    clippy) carry stdin=DEVNULL — the house law git_backend states: a
    tool that reads stdin parks on the orchestrator's terminal input
    otherwise. And the cargo seat is never literally eternal: a
    timeout=None construction still draws the hard ceiling."""
    import inspect
    from capybase import process_hygiene
    from capybase.adapters import lsp as lsp_mod
    src = inspect.getsource(process_hygiene)
    # LAW-MOVED (RR57-78): the seats ride the bounded runner (Popen +
    # start_new_session + killpg; process hygiene's); the stdin wall
    # lives THERE now — every subprocess spawn carries it.
    runs = re_count(r"subprocess\.Popen\(", src)
    walls = re_count(r"stdin=subprocess\.DEVNULL", src) + re_count(
        r"stdin=stdin", src)
    assert runs > 0 and walls >= runs, (
        f"every subprocess spawn carries the stdin wall "
        f"({walls} for {runs})")
    assert lsp_mod._CARGO_HARD_CEILING_S == 3600, (
        "the never-infinite ceiling for S30-240 unbounded constructions")
    # the ceiling engages exactly when the construction is unbounded
    body = inspect.getsource(lsp_mod.RustAnalyzerRunner._check_cargo)
    assert "_CARGO_HARD_CEILING_S" in body


def re_count(pat, text):
    import re
    return len(re.findall(pat, text))


# ---------------------------------------------------------------------------
# RR39-13 — the completion-signal gate at every lock arm
# ---------------------------------------------------------------------------

def test_rr39_13_completed_pytest_failure_quoting_lock_phrase():
    """A COMPLETED pytest failure whose assertion text says "database
    is locked" (sqlite-quorum tests assert the phrase verbatim) is a
    FAILED verdict, not transient contention — pre-fix it burned three
    full-suite re-runs and demoted the real diagnostics."""
    out = (
        "=================================== FAILURES ===================================\n"
        "sqlite3.OperationalError: database is locked\n"
        "================== 1 failed, 2 passed in 0.05s ==================\n")
    v = parse_pytest(out, "", returncode=1)
    assert v.kind == "failed", (
        "the lock phrase is PROGRESS, not the verdict (RR34-33's law "
        "at the seat it missed)")


def test_rr39_13_dispatch_cargo_panic_not_contention():
    """A cargo FAILED result whose panic says "address already in use"
    classifies as failed through the dispatch (parse_cargo's own
    verdict on the identical text) — pre-fix the dispatch's
    tool-agnostic lock arm fired BEFORE the tool dispatch."""
    out = ("thread 'main' panicked: Address already in use (os error 98)\n"
           "test result: FAILED. 1 passed; 0 failed; 0 ignored\n")
    v = classify_test_output("cargo test", out, "", returncode=101,
                             timed_out=False)
    assert v.kind == "failed"


def test_rr39_13_real_contention_still_transient_control():
    """Control (green both sides): output with a lock phrase and NO
    completion signal is still transient contention at both seats."""
    v1 = parse_pytest(
        "E   OSError: [Errno 98] Address already in use\n", "",
        returncode=2)
    assert v1.kind == "lock_contention"
    v2 = classify_test_output(
        "cargo test", "Blocking waiting for file lock on build directory\n",
        "", returncode=124, timed_out=True)
    assert v2.kind == "lock_contention"


# ---------------------------------------------------------------------------
# RR39-14 — the specifier keep runs on the masked line
# ---------------------------------------------------------------------------

def test_rr39_14_string_content_never_resurrects_as_shape():
    """A deleted region's multi-line raw string (R\"(...)\", legal C++)
    whose content carries a bare `private:` line must not resurrect as
    the container's shape — pre-fix the raw-line match kept the string
    content line while its opener dropped, and the kept addition was
    re-locked under the INVENTED specifier (RR37-31's own harm shape,
    reinvented from string content)."""
    from capybase.merge_intent import deletion_respecting_union
    docblock = ('    static const char* DOC = R"(\n'
                'private:\n'
                '    legacy note\n'
                ')", 0;\n')
    base = ("class W {\n"
            "public:\n"
            "    void run();\n" + docblock + "};\n")
    survivor = ("class W {\n"
                "public:\n"
                "    void run();\n" + docblock +
                "    void stop();\n"
                "};\n")
    out = deletion_respecting_union(base, survivor, "cpp")
    assert out is not False
    assert not any(l.strip() == "private:" for l in out.split("\n")), (
        "pre-fix: a bare private: line resurrected from the raw "
        "string's content, re-locking void stop();")
    assert "void stop();" in out


def test_rr39_14_real_specifiers_kept_control():
    """Control (green both sides, RR37-31's landed law): a REAL access
    specifier in the container's body stays kept."""
    from capybase.merge_intent import deletion_respecting_union
    base = ("class W {\n"
            "public:\n"
            "    void run();\n"
            "private:\n"
            "    int hidden_;\n"
            "};\n")
    survivor = ("class W {\n"
                "public:\n"
                "    void run();\n"
                "private:\n"
                "    int hidden_;\n"
                "    void stop();\n"
                "};\n")
    out = deletion_respecting_union(base, survivor, "cpp")
    assert out is not False
    assert "private:" in out


# ---------------------------------------------------------------------------
# RR39-15 — the unknown operation rides the skipped channel
# ---------------------------------------------------------------------------

def test_rr39_15_unknown_operation_lands_in_skipped():
    """The model emits "update" (practically invited by the §8 rule
    text "Update renamed identifiers…") — pre-fix the dispatch no-oped
    silently: succeeded=True, the stale comment intact,
    skipped_actions empty, all event counts zero (a disposition
    recorded as taken, never applied, never journaled)."""
    from capybase.comment_reconciler import (
        CommentAction, CommentPlan, LedgerEntry, apply_comment_plan)
    import uuid
    lid = f"cl:{uuid.uuid4().hex[:8]}:0"
    resolved = "int a = 1;  // stale name: b\n"
    entries = [LedgerEntry(
        lineage_id=lid, version="resolved",
        text="// stale name: b",
        cls=None, start=resolved.index("//"), end=len(resolved))]
    plan = CommentPlan(actions=[
        CommentAction(lineage_id=lid, operation="update",
                      text="renamed: a")])
    out, skipped = apply_comment_plan(resolved, entries, plan, "cpp")
    assert out == resolved, "the unknown op must not fabricate an edit"
    assert skipped and skipped[0][0] == "unknown_operation", (
        "the disposition rides the skipped channel with its own cause "
        "(pre-fix: silent no-op under a reconciled-plan verdict)")
    assert skipped[0][1] == lid and skipped[0][2] == "update"


# ---------------------------------------------------------------------------
# RR39-09 carry (the second review) — every candidate-facing spawn in
# verification reads from nowhere: the shell tree, the python shadow,
# and the rust shadow (the module law's own words).
# ---------------------------------------------------------------------------

def test_rr39_09_verification_spawns_never_inherit_stdin():
    import inspect
    import re
    from capybase import verification as V
    src = inspect.getsource(V)
    walls = len(re.findall(r"stdin=subprocess\.DEVNULL", src))
    assert walls >= 3, (
        f"the candidate-facing spawns carry the stdin wall (got "
        f"{walls}: the shell tree, the python shadow, the rust shadow)")
    for seat in ("def _run_shell_tree", "def _run_rust_shadow_test"):
        i = src.index(seat)
        region = src[i:i + 3000]
        # LAW-MOVED (RR57-78): the rust shadow spawn delegates to the
        # bounded runner (Popen + start_new_session + killpg) —
        # the wall lives there; the seat asserts the delegation.
        if seat.endswith("_run_rust_shadow_test"):
            assert "_run_bounded" in region, (
                "the rust shadow spawn delegates to the bounded runner")
            continue
        assert "stdin=subprocess.DEVNULL" in region, (
            f"the {seat[4:]} spawn reads from nowhere")
