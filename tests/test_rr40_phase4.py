"""Round 40 (REVIEW-REPORT-28) Phase 4 pins — RR40-21..28.

Every victim was live-probed through the real production entries
before the fix (probe transcripts in the session); all pins were
stash-verified RED pre-fix with the controls green both sides.
RR40-21 is DEFENSIVE: snapshot_unmerged builds every path from its
ls-files -u records (never record-less), so the empty replay is
reachable only through a hand-built snapshot — the pin holds the
contract directly. RR40-28's harm reproduced through a different seat
than the report named (merge_intent._coverage_against, not the
convergence window) — documented at its pin.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

from tests.conftest import git


# ---------------------------------------------------------------------------
# RR40-21 — a record-less snapshot never replays a lone NUL
# ---------------------------------------------------------------------------

def test_rr40_21_recordless_snapshot_restores(tmp_path):
    """Pre-fix the empty payload went to update-index as b"\\0" —
    `fatal: malformed index info` (128) — and the restore reported
    False for a snapshot with nothing to replay."""
    from capybase.git_backend import GitBackend
    repo = tmp_path / "r"
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    (repo / "a.txt").write_text("x\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-q", "-m", "b")
    g = GitBackend(repo)
    marker = b"<<<<<<< ours\nx\n=======\ny\n>>>>>>> theirs\n"
    assert g.restore_unmerged({"a.txt": (marker, [])}) is True
    assert (repo / "a.txt").read_bytes() == marker, (
        "the worktree half of the restore still lands")


# ---------------------------------------------------------------------------
# RR40-22 — decompose_unit keeps its docstring and its own frame
# ---------------------------------------------------------------------------

def test_rr40_22_docstring_and_no_module_frame_cache():
    """Pre-fix the frame-cache assignment preceded the triple-quoted
    string, so decompose_unit.__doc__ was None, and the frame lived in
    a module-global list (a cross-call/re-entrant leak)."""
    import capybase.oversized as O
    assert (O.decompose_unit.__doc__ or "").startswith(
        "The interior components of one unit")
    assert not hasattr(O, "_frame_text_cache")


# ---------------------------------------------------------------------------
# RR40-23 — side-local identifiers are tokens, not substrings
# ---------------------------------------------------------------------------

def test_rr40_23_short_identifier_leak_is_caught():
    """The report's shape: `res` leaked from replayed into the sbcr
    candidate undeclared — pre-fix `res in base` matched `int result`
    and the guard returned None."""
    from capybase.edit_patterns import _has_undeclared_side_local_identifier
    cand = "int compute(void) {\n    prepare();\n    return res;\n}\n"
    base = ("int result = 0;\nint compute(void) {\n    prepare();\n"
            "    return 0;\n}\n")
    rep = "int compute(void) {\n    int res = fetch();\n    return res;\n}\n"
    assert _has_undeclared_side_local_identifier(
        cand, base, base, rep) == "res"
    # control: the identifier genuinely in base (a token) is not
    # side-local
    base_tok = base.replace("result", "res")
    assert _has_undeclared_side_local_identifier(
        cand, base_tok, base_tok, rep) is None


# ---------------------------------------------------------------------------
# RR40-24 — the no-progress signature never crashes on its input
# ---------------------------------------------------------------------------

def test_rr40_24_signature_accepts_raw_strings_and_none_messages():
    """Pre-fix a raw string failure raised AttributeError (.message) and
    a None message raised TypeError (re.sub) — a validation failure
    became a process crash in the repair loop."""
    from capybase.diagnostic_text import _hard_failure_signature
    sig = _hard_failure_signature(["bare failure at line 12"])
    assert sig == frozenset({(("", "[other] bare failure at line N"), 1)})
    assert _hard_failure_signature(
        [SimpleNamespace(validator="v", message=None)]) == frozenset(
        {(("v", "[other] "), 1)})
    # control: the structured shape's signature is unchanged
    assert _hard_failure_signature([SimpleNamespace(
        validator="syntax", message="line 3: invalid syntax")]) == frozenset(
        {(("syntax", "[syntax] line N: invalid syntax"), 1)})


# ---------------------------------------------------------------------------
# RR40-25 — boundary glue: both closers, the file's own terminator
# ---------------------------------------------------------------------------

_SEAM = ("def f():\n    '''Doc of f\n    body text\n"
         "    '''Second doc.'''\n    return 1\n")


def test_rr40_25_single_quote_seam_is_repaired():
    """The docstring seam with ''' quotes: the next unit's opener
    closed the still-open docstring and left its text as code. Pre-fix
    variant B tried only '\"\"\"' and declined."""
    from capybase.diagnostic_text import _try_boundary_glue
    assert _try_boundary_glue(_SEAM) == (
        "def f():\n    '''Doc of f\n    body text\n'''\n"
        "    '''Second doc.'''\n    return 1\n")


def test_rr40_25_crlf_seam_stays_crlf():
    """Pre-fix the inserted closer was a bare-LF line inside a CRLF
    file (mixed endings shipped)."""
    from capybase.diagnostic_text import _try_boundary_glue
    dq_crlf = _SEAM.replace("'''", '"""').replace("\n", "\r\n")
    out = _try_boundary_glue(dq_crlf)
    assert out is not None
    assert out.count("\n") == out.count("\r\n"), "no bare LF"
    assert '\r\n"""\r\n' in out
    # control: the LF double-quote seam is byte-identical to pre-fix
    assert _try_boundary_glue(_SEAM.replace("'''", '"""')) == (
        'def f():\n    """Doc of f\n    body text\n"""\n'
        '    """Second doc."""\n    return 1\n')


# ---------------------------------------------------------------------------
# RR40-26 — the triple-quote closer lands before the CR
# ---------------------------------------------------------------------------

def test_rr40_26_closer_splices_before_the_terminator():
    """Pre-fix: 'abc\\r\"\"\"' — the closer glued after the carriage
    return in a CRLF file."""
    from capybase.diagnostic_text import _python_triple_quote_fix
    assert _python_triple_quote_fix(
        'def f():\r\n    s = """abc\r\n    return 1\r\n', 3) == (
        'def f():\r\n    s = """abc"""\r\n    return 1\r\n')
    # control: LF unchanged
    assert _python_triple_quote_fix(
        'def f():\n    s = """abc\n    return 1\n', 3) == (
        'def f():\n    s = """abc"""\n    return 1\n')


# ---------------------------------------------------------------------------
# RR40-27 — contiguous same-side chunks butt together
# ---------------------------------------------------------------------------

def test_rr40_27_contiguous_chunks_get_no_blank():
    """Pre-fix blanks_before == 0 appended the empty separator piece,
    and the join turned it into a blank line between adjacent
    statements. DEFENSIVE (review): decompose_chunks — the only chunk
    producer — flushes a same-side chunk only at a blank line, so a
    contiguous same-side pair exists only in a hand-built chunk list;
    the pin holds the materialize contract directly."""
    from capybase.splice_selection import materialize
    chunks = [
        {"id": "a", "side": "current", "index": 0, "blanks_before": 0,
         "lines": ["int a;", "int b;"]},
        {"id": "b", "side": "current", "index": 1, "blanks_before": 0,
         "lines": ["int c;"]},
    ]
    assert materialize(chunks, ["a", "b"], []) == "int a;\nint b;\nint c;"
    # control: one original blank restores exactly one
    chunks[1]["blanks_before"] = 1
    assert materialize(chunks, ["a", "b"], []) == (
        "int a;\nint b;\n\nint c;")
    # control: CRLF one-blank separator unchanged
    crlf = [dict(c, lines=[ln + "\r" for ln in c["lines"]]) for c in chunks]
    assert materialize(crlf, ["a", "b"], []) == (
        "int a;\r\nint b;\r\n\r\nint c;\r")


# ---------------------------------------------------------------------------
# RR40-28 — the convergence window compares normalized lines
# ---------------------------------------------------------------------------

_BLOCK_4 = ("    def dead(self):\n        # old impl\n"
            "        do_thing()\n        cleanup()\n")
_BLOCK_8 = "".join("    " + ln + "\n" for ln in _BLOCK_4.splitlines())


def _reindent_repo(repo: Path) -> dict:
    """base carries dead() inside class A (indent 4); onto RE-INDENTS it
    (into a nested class, indent 8) and then DELETES it; the replayed
    side carries the same re-indent; the result resurrects the
    re-indented block."""
    head = "class A:\n    def useful(self):\n        return 1\n\n"
    nest = "class A:\n    class Inner:\n        pass\n\n"
    git(repo, "init", "-q", "-b", "main")
    (repo / "app.py").write_text(head + _BLOCK_4)
    git(repo, "add", "app.py")
    git(repo, "commit", "-q", "-m", "base")
    base_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "branch", "feat")
    (repo / "app.py").write_text(nest + _BLOCK_8)
    git(repo, "commit", "-q", "-am", "main: nest dead()")
    (repo / "app.py").write_text(nest)
    git(repo, "commit", "-q", "-am", "main: remove dead() cleanup")
    onto_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    git(repo, "checkout", "-q", "feat")
    (repo / "app.py").write_text(nest + _BLOCK_8 + "# replay edit\n")
    git(repo, "commit", "-q", "-am", "feat: nest + edit")
    replayed_oid = git(repo, "rev-parse", "HEAD").stdout.strip()
    return {"base_oid": base_oid, "onto_oid": onto_oid,
            "result_oid": replayed_oid, "replayed_oid": replayed_oid}


def test_rr40_28_reindented_resurrection_is_flagged(tmp_path):
    """The report's harm, end-to-end: a deleted block resurrected
    RE-INDENTED slipped past the scanner. CALIBRATED SEAT: the
    report's window-compare mechanism cannot occur (candidates are
    verbatim slices of base's own lines, so base's window always
    matches); the block was invisible one step EARLIER — the exact-
    line coverage scored base's 4-space dead() at zero against the
    result's 8-space copy (probed: detect_resurrection == [])."""
    from capybase.git_backend import GitBackend
    from capybase.resurrection import scan_resurrections
    ctx = _reindent_repo(tmp_path)
    findings = scan_resurrections(GitBackend(tmp_path), **ctx)
    assert [f.path for f in findings] == ["app.py"]
    assert any("do_thing()" in b.text for b in findings[0].blocks)


def test_rr40_28_true_convergent_addition_still_skips(tmp_path):
    """Control (green both sides): a block only the replayed side ADDED
    (onto deleted nothing) never flags. Note: this does not reach the
    RR22-05 convergent-addition filter — no deletion means no
    candidate, and the filter is unreachable for any candidate (the
    ledger's ROUND 40 observation); the normalization's own controls
    live in tests/test_rr40_review.py."""
    from capybase.git_backend import GitBackend
    from capybase.resurrection import scan_resurrections
    git(tmp_path, "init", "-q", "-b", "main")
    (tmp_path / "m.py").write_text("x = 1\n")
    git(tmp_path, "add", "m.py")
    git(tmp_path, "commit", "-q", "-m", "base")
    base_oid = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    git(tmp_path, "branch", "feat")
    (tmp_path / "m.py").write_text("x = 1\n")
    git(tmp_path, "commit", "-q", "--allow-empty", "-m", "main: noop")
    onto_oid = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    git(tmp_path, "checkout", "-q", "feat")
    (tmp_path / "m.py").write_text(
        "x = 1\ndef added():\n    a = 1\n    b = 2\n    return a + b\n")
    git(tmp_path, "commit", "-q", "-am", "feat: add")
    rep = git(tmp_path, "rev-parse", "HEAD").stdout.strip()
    assert scan_resurrections(
        GitBackend(tmp_path), base_oid=base_oid, onto_oid=onto_oid,
        result_oid=rep, replayed_oid=rep) == []
