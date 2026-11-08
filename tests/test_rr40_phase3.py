"""Round 40 (REVIEW-REPORT-28) Phase 3 pins — RR40-14..20.

Every victim was live-probed through the real production entries
before the fix (probe transcripts in the session); all pins were
stash-verified RED pre-fix with the controls green both sides.
RR40-18's timeout half is CALIBRATED OUT (S30-240/RR7-38's documented
no-subprocess-cap doctrine — the pin documents the disposition); its
stdin half is fully behavioral.
"""

from __future__ import annotations

import shutil
import subprocess
from types import SimpleNamespace

import pytest


# ---------------------------------------------------------------------------
# RR40-14 — '--' before the dashed path
# ---------------------------------------------------------------------------

def _mkdash(repo) -> str:
    """A repo whose ONLY conflict is the dashed path '-v'."""
    repo.mkdir()

    def g(*args):
        subprocess.run(["git", "-C", str(repo), *args], check=True,
                       capture_output=True)
    g("init", "-q", "-b", "main")
    g("config", "user.email", "t@t")
    g("config", "user.name", "t")
    (repo / "-v").write_text("base\n")
    (repo / "k.txt").write_text("x\n")
    g("add", "--", "-v", "k.txt")
    g("commit", "-qm", "b")
    g("checkout", "-qb", "side")
    (repo / "-v").write_text("side\n")
    g("commit", "-qam", "s")
    g("checkout", "-q", "main")
    (repo / "-v").write_text("main\n")
    g("commit", "-qam", "m")
    subprocess.run(["git", "-C", str(repo), "merge", "-q", "side"],
                   capture_output=True)
    assert subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-u"], capture_output=True,
        text=True).stdout.strip(), "fixture contract: the merge conflicts"
    return str(repo)


def test_rr40_14_dashed_path_restores(tmp_path):
    """Pre-fix `--force-remove -v` parsed '-v' as a flag and the
    restore of the dashed path failed end-to-end (probed: False)."""
    from capybase.git_backend import GitBackend
    repo = _mkdash(tmp_path / "r")
    g = GitBackend(repo)
    snap = g.snapshot_unmerged()
    assert snap and "-v" in snap
    assert g.restore_unmerged(snap) is True, (
        "the dashed path replays through update-index")


# ---------------------------------------------------------------------------
# RR40-15 — the escaper never truncates call arguments
# ---------------------------------------------------------------------------

def test_rr40_15_call_arguments_never_truncate():
    """The report's victim: the non-greedy body closed resolved_text at
    the `",` of `printf("fmt %d\\n", value)` and json-repair then
    salvaged the TRUNCATED code ('printf("format string: %d') as a
    successful parse."""
    from capybase.adapters.parsers import parse_resolution_json
    data, _ = parse_resolution_json(
        '{"resolved_text": "printf("format string: %d\\n", value);\n'
        'log_message("error", err);", "explanation": "kept both"}')
    # the model's \\n escape decodes to a REAL newline in the code
    assert data.get("resolved_text") == (
        'printf("format string: %d\n", value);\n'
        'log_message("error", err);')
    # a single-line shape stays on the STRICT tier (no repair salvage)
    data, warns = parse_resolution_json(
        '{"resolved_text": "log_message("error", err);", "e": 1}')
    assert data.get("resolved_text") == 'log_message("error", err);'
    assert warns == []
    # brace-initialised literals ('"b"}' ends a value in the old regex)
    data, _ = parse_resolution_json(
        '{"code": "names = {"a", "b"};\\nint n = 2;"}')
    assert data.get("code") == 'names = {"a", "b"};\nint n = 2;'
    # a fake next-key INSIDE the code never takes the real key's text
    data, _ = parse_resolution_json(
        '{"resolved_text": "d = {"a": "x", "explanation": "y"}", '
        '"explanation": "real"}')
    assert data == {"resolved_text": 'd = {"a": "x", "explanation": "y"}',
                    "explanation": "real"}


def test_rr40_15_layouts_and_valid_json_stand():
    """Fenced pairs, prose wrappers, two-object responses, and valid
    JSON (strict-first, byte-identical). Not a pure control: the fenced
    call-quote pair was RED pre-fix (it parsed only through json-repair
    — 'fenced block salvaged via json-repair' — now strict, no
    warning); the valid-JSON leg is green both sides."""
    from capybase.adapters.parsers import parse_resolution_json
    data, warns = parse_resolution_json(
        "```json\n"
        '{"changes": [{"search": "f("a", y)", "replace": "g("b", y)"}],'
        ' "explanation": "swap"}\n```')
    assert data["changes"] == [{"search": 'f("a", y)',
                                "replace": 'g("b", y)'}] and warns == []
    data, _ = parse_resolution_json(
        'Here.\n{"resolved_text": "log("x", 1);", "e": 1}\n'
        "Note the {placeholder} stays.")
    assert data.get("resolved_text") == 'log("x", 1);'
    data, _ = parse_resolution_json(
        '{"resolved_text": "first"}\nmore prose\n'
        '{"resolved_text": "g("x", 2);"}')
    assert data.get("resolved_text") == 'g("x", 2);'
    data, warns = parse_resolution_json(
        '{"resolved_text": "printf(\\"a\\", b);", "explanation": "fine"}')
    assert data == {"resolved_text": 'printf("a", b);',
                    "explanation": "fine"} and warns == []


# ---------------------------------------------------------------------------
# RR40-16 — divergent bodies under matching signatures decline
# ---------------------------------------------------------------------------

def test_rr40_16_divergent_bodies_decline_in_every_language():
    """Pre-fix the guard compared SIGNATURES only (and never saw Python
    defs at all): both sides adding `def helper():` / `int calc(int x)`
    / `pub fn helper()` with divergent bodies merged into one function
    with BOTH bodies under the shared header."""
    from capybase.structural_resolver import _try_convergent_addition_merge
    assert _try_convergent_addition_merge(
        "import os\n", "import os\n\ndef helper():\n    return 1\n",
        "import os\n\ndef helper():\n    return 2\n") is None
    cur = ("#include <stdio.h>\n\n/* compute */\n"
           "int calc(int x) {\n    log(x);\n    return x + 1;\n}\n")
    rep = ("#include <stdio.h>\n\n/* compute */\n"
           "int calc(int x) {\n    log(x);\n    return x * 2;\n}\n")
    assert _try_convergent_addition_merge("#include <stdio.h>\n", cur,
                                          rep) is None
    cur = ("use x::*;\n\npub fn helper(a: u8) -> u8 {\n"
           "    let t = a + 1;\n    t\n}\n")
    rep = ("use x::*;\n\npub fn helper(a: u8) -> u8 {\n"
           "    let t = a * 2;\n    t\n}\n")
    assert _try_convergent_addition_merge("use x::*;\n", cur, rep) is None


def test_rr40_16_designed_convergences_still_merge():
    """Controls (byte-identical output both sides, checked pre-fix):
    the SAME function with EQUAL bodies on both sides plus per-side
    extras — in each of the three languages the body compare reads —
    and identical additions. Shapes that never converged (disjoint
    additions; a decl-only side against decl+def, which the signature
    compare already declines) are not this guard's to decide."""
    from capybase.structural_resolver import _try_convergent_addition_merge
    assert _try_convergent_addition_merge(
        "import os\n", "import os\n\ndef helper():\n    return 1\n",
        "import os\n\ndef helper():\n    return 1\n") == (
        "import os\n\ndef helper():\n    return 1\n\n")
    assert _try_convergent_addition_merge(
        "import os\n",
        "import os\n\ndef helper():\n    return 1\n\nA = 1\n",
        "import os\n\ndef helper():\n    return 1\n\nB = 2\n") == (
        "import os\n\ndef helper():\n    return 1\n\nA = 1\n\n\nB = 2\n")
    assert _try_convergent_addition_merge(
        "#include <stdio.h>\n",
        "#include <stdio.h>\n\nint calc(int x) {\n    return x + 1;\n}\n"
        "#define A 1\n",
        "#include <stdio.h>\n\nint calc(int x) {\n    return x + 1;\n}\n"
        "#define B 2\n") == (
        "#include <stdio.h>\n\nint calc(int x) {\n    return x + 1;\n}\n"
        "#define A 1\n\n#define B 2\n")
    assert _try_convergent_addition_merge(
        "use x::*;\n",
        "use x::*;\n\npub fn helper(a: u8) -> u8 {\n    a + 1\n}\n"
        "const A: u8 = 1;\n",
        "use x::*;\n\npub fn helper(a: u8) -> u8 {\n    a + 1\n}\n"
        "const B: u8 = 2;\n") == (
        "use x::*;\n\npub fn helper(a: u8) -> u8 {\n    a + 1\n}\n"
        "const A: u8 = 1;\n\nconst B: u8 = 2;\n")


# ---------------------------------------------------------------------------
# RR40-17 — the cycle key survives the random temp name
# ---------------------------------------------------------------------------

@pytest.mark.skipif(shutil.which("gcc") is None,
                    reason="drives the real gcc for its temp-file names")
def test_rr40_17_signature_survives_the_random_tempfile_name():
    """Pre-fix the standalone compiles named a fresh NamedTemporaryFile
    per run — the same diagnostic never repeated its signature and the
    cycle check was blind (probed through the real gcc)."""
    from capybase.whole_file_outcomes import RepairOscillationTracker
    from capybase.verification import _compile_ccs
    msgs = [_compile_ccs("int f(void) { return 1 }\n", cc_path="gcc",
                         std="c11", suffix=".c")[1] for _ in range(2)]
    assert msgs[0] != msgs[1], "fixture contract: the temp names differ"
    t = RepairOscillationTracker()
    s1 = RepairOscillationTracker.signature(
        [SimpleNamespace(message=msgs[0])])
    t.record([(None, SimpleNamespace(provenance="deterministic_x"))], s1)
    s2 = RepairOscillationTracker.signature(
        [SimpleNamespace(message=msgs[1])])
    assert t.is_cycle(s2), "the same diagnostic is the same state"
    # control (green both sides): DIFFERENT stable files stay distinct
    assert RepairOscillationTracker.signature(
        [SimpleNamespace(message="/tmp/capy-case-1/r/a.c:3:1: error: x")]
    ) != RepairOscillationTracker.signature(
        [SimpleNamespace(message="/tmp/capy-case-1/r/b.c:3:1: error: x")])


# ---------------------------------------------------------------------------
# RR40-18 — stdin isolation (timeout half calibrated out: S30-240)
# ---------------------------------------------------------------------------

def test_rr40_18_syntax_compiles_isolate_stdin(monkeypatch):
    """Pre-fix the syntax-compile seats inherited the parent's stdin —
    a wrapper or crash reporter reading it blocked on the controlling
    tty in headless runs. All three pass DEVNULL now. The rustc TIMEOUT
    the finding also asked for is NOT a working cap (RR7-38/S30-240:
    heavy macro expansion legitimately exceeds any fixed cap) — the
    review gave it RR39-09's never-infinite ceiling instead (the cargo
    seat's: no honest compile touches it; a degenerate candidate cannot
    park the engine forever; a hit reads as undecidable)."""
    import capybase.verification as V
    from capybase.adapters.lsp import _CARGO_HARD_CEILING_S
    seen: list[dict] = []

    def _cap(*a, **kw):
        seen.append(kw)
        return subprocess.CompletedProcess(
            kw.get("args") or a[0], 0, "", "")

    monkeypatch.setattr(V.subprocess, "run", _cap)
    V._ccs_syntax_compile("int x;\n", timeout=9.0)
    V._rustc_metadata_compile("fn main() {}\n")
    V._compile_python("x = 1\n")
    assert seen[0].get("stdin") is subprocess.DEVNULL
    assert seen[0].get("timeout") == 9.0
    assert seen[1].get("stdin") is subprocess.DEVNULL
    assert seen[1].get("timeout") == _CARGO_HARD_CEILING_S
    assert seen[2].get("stdin") is subprocess.DEVNULL


def test_rr40_18_rustc_ceiling_reads_undecidable(monkeypatch):
    """The ceiling's hit is UNKNOWN (None — 'not checked'), never a
    syntax failure."""
    import capybase.verification as V

    def _hang(*a, **kw):
        raise subprocess.TimeoutExpired(cmd="rustc", timeout=kw["timeout"])

    monkeypatch.setattr(V.subprocess, "run", _hang)
    assert V._rustc_metadata_compile("fn main() {}\n") is None


# ---------------------------------------------------------------------------
# RR40-19 — the blanked worktree speaks the unit's comment syntax
# ---------------------------------------------------------------------------

def _rust_unit(wt: str):
    from capybase.conflict_model import ConflictSide, ConflictUnit
    lines = wt.split("\n")
    lo = lines.index("<<<<<<< CURRENT")
    hi = lines.index(">>>>>>> REPLAYED")
    return ConflictUnit(
        session_id="s", step_index=0, path="src/lib.rs", language="rust",
        unit_id="u0", marker_span=(lo, hi),
        base=ConflictSide(label="BASE", text="    let y = x;\n"),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE",
                             text="    let y = x + 1;\n"),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE",
                              text="    let y = x * 2;\n"),
        original_worktree_text=wt)


def test_rr40_19_rust_enclosing_node_blanks_in_rust():
    """Pre-fix the shared substrate blanked with '#' — '#
    conflict-marker' is attribute syntax in Rust, and the '#' lines
    rode enclosing_node_text into the model's prompts."""
    from capybase.conflict_extractor import _enrich_structural
    from capybase.config import Config
    wt = ("fn helper() -> i32 {\n    1\n}\n\n"
          "fn compute(x: i32) -> i32 {\n"
          "<<<<<<< CURRENT\n    let y = x + 1;\n=======\n"
          "    let y = x * 2;\n>>>>>>> REPLAYED\n    y\n}\n")
    unit = _rust_unit(wt)
    _enrich_structural([unit], wt, "unused", Config().structural)
    md = unit.structural_metadata
    text = md.get("enclosing_node_text", "")
    assert md.get("enclosing_node_type") == "function"
    assert "# " not in text, "the blanked lines are Rust comments"
    assert text.count("// conflict-marker") == 3
    assert md.get("enclosing_node_signature") == "fn compute(x: i32) -> i32 {"
    assert md.get("sibling_entities") == ["fn helper() -> i32 {"]
    assert md.get("ast_fingerprint_base_outside") is not None


def test_rr40_19_python_enrichment_stands():
    """Control (green both sides): '#' is Python's comment syntax."""
    from capybase.conflict_extractor import _enrich_structural
    from capybase.config import Config
    from tests.test_rr39_phase7 import _unit
    worktree = ("def f1():\n    a = 1\n"
                "<<<<<<< HEAD\n    x = 1\n=======\n    x = 2\n>>>>>>> side\n"
                "    return a\n")
    u = _unit(marker_span=(2, 6), unit_id="m.py:1",
              original_worktree_text=worktree)
    _enrich_structural([u], worktree, "def f1():\n    pass\n",
                       Config().structural)
    text = u.structural_metadata.get("enclosing_node_text", "")
    assert "# conflict-marker" in text
    assert u.structural_metadata.get(
        "enclosing_node_signature", "").startswith("def f1(")


# ---------------------------------------------------------------------------
# RR40-20 — whitespace-only lines normalize to ""
# ---------------------------------------------------------------------------

def test_rr40_20_blank_line_indentation_is_not_a_preimage_difference():
    """Pre-fix the greedy lead group swallowed a whitespace-only line
    whole ('    ' survived as indentation) while a bare blank stayed ''
    — the same hunk hashed apart and rerere missed on blank-line
    indentation alone (probed). (The report quoted a stale min_lead
    mechanism; the harm reproduced through the current normalizer.)"""
    from capybase.exact_reuse import _normalize_preimage
    a = _normalize_preimage("def f():\n    x = 1\n    \n    y = 2")
    b = _normalize_preimage("def f():\n    x = 1\n\n    y = 2")
    assert a == b
    # control: CONTENT indentation stays semantic (RR18-43's law)
    assert _normalize_preimage("    x") != _normalize_preimage("  x")
    assert _normalize_preimage("  x") != _normalize_preimage("x")
