"""Tests for deterministic C/C++ repair rungs (fix-it carrier safety,
side-consensus brace signs, and side-consistency deterministic ordering)."""
from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest

from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit
from capybase.deterministic_rungs import (
    _try_gcc_fixit_repair,
    _try_side_consensus_repair,
    _try_side_consistency_repair,
)

GCC = shutil.which("gcc")


def _wf_unit(path: str, lang: str, cur: str, rep: str, base: str = "") -> ConflictUnit:
    return ConflictUnit(
        session_id="s", step_index=1, path=path, language=lang,
        conflict_type="UU", unit_id=f"{path}:wf", unit_kind="whole_file",
        base=ConflictSide(label="BASE", text=base or cur),
        current=ConflictSide(label="CURRENT_UPSTREAM_SIDE", text=cur),
        replayed=ConflictSide(label="REPLAYED_COMMIT_SIDE", text=rep),
        original_worktree_text=cur, marker_span=None,
    )


def _cand(unit: ConflictUnit, text: str) -> CandidateResolution:
    return CandidateResolution(
        candidate_id=f"{unit.unit_id}:llm", unit_id=unit.unit_id,
        model_name="m", resolved_text=text,
        prompt_version="v", provenance="plain_llm",
    )


@pytest.mark.skipif(not GCC, reason="gcc not installed")
def test_gcc_fixit_second_write_roundtrips_surrogateescape_carriers():
    """The monotonicity re-check temp write must accept lone-surrogate
    carrier bytes (non-UTF-8 bytes in comments/strings) without raising
    UnicodeEncodeError or leaking temp files."""
    src = (
        "// caf\udce9\n"
        "int foo = 1;\n"
        "int f(void) { return fooo; }\n"
    )
    unit = _wf_unit("src/a.c", "c", src, src)
    cand = _cand(unit, src)
    failures = [SimpleNamespace(
        message="src/a.c:3:22: error: 'fooo' undeclared (first use in this function)"
    )]
    out = _try_gcc_fixit_repair(failures, src, [(unit, cand)], 0)
    assert out is not None
    assert "return foo;" in out[0][1].resolved_text
    assert "\udce9" in out[0][1].resolved_text


@pytest.mark.skipif(not GCC, reason="gcc not installed")
def test_gcc_fixit_columns_are_bytes_on_a_multibyte_line():
    """gcc's fix-it columns count bytes, and the run compiles under
    LC_ALL=C; the applier slices the line as characters. One two-byte
    character left of the hint shifted the splice one character right:
    the suggested repair was cut into a line that no longer compiled,
    and the re-gate refused it. The hint must land where gcc put it."""
    src = (
        "int foo = 1;\n"
        "int f(void) { /* é */ return fooo; }\n"
    )
    unit = _wf_unit("src/a.c", "c", src, src)
    cand = _cand(unit, src)
    failures = [SimpleNamespace(
        message="src/a.c:2:30: error: 'fooo' undeclared (first use in this function)"
    )]
    out = _try_gcc_fixit_repair(failures, src, [(unit, cand)], 0)
    assert out is not None, "the compiler's own repair was refused"
    text = out[0][1].resolved_text
    assert "int f(void) { /* é */ return foo; }" in text
    # a wider gap: three two-byte characters left of the hint
    src3 = (
        "int foo = 1;\n"
        "int f(void) { /* ééé */ return fooo; }\n"
    )
    unit3 = _wf_unit("src/a.c", "c", src3, src3)
    out3 = _try_gcc_fixit_repair(
        [SimpleNamespace(message="src/a.c:2:34: error: 'fooo' undeclared")],
        src3, [(unit3, _cand(unit3, src3))], 0)
    assert out3 is not None
    assert "int f(void) { /* ééé */ return foo; }" in out3[0][1].resolved_text


def test_side_consensus_brace_arms_append_missing_and_remove_extra():
    """brace_delta is opens - closes: a candidate missing its closing '}' has
    delta +1 (> sides' 0) and must append '}'; one with an extra '}' has
    delta -1 (< sides' 0) and must strip the trailing '}'."""
    balanced = "int f(void) {\n    return 1;\n}\n"
    missing_close = "int f(void) {\n    return 1;\n"
    extra_close = "int f(void) {\n    return 1;\n}\n}\n"
    u = _wf_unit("src/b.c", "c", balanced, balanced)

    out_missing = _try_side_consensus_repair(
        [], missing_close, [(u, _cand(u, missing_close))], 0)
    assert out_missing is not None
    assert out_missing[0][1].resolved_text.count("{") == out_missing[0][1].resolved_text.count("}")

    out_extra = _try_side_consensus_repair(
        [], extra_close, [(u, _cand(u, extra_close))], 0)
    assert out_extra is not None
    assert out_extra[0][1].resolved_text.count("{") == out_extra[0][1].resolved_text.count("}")


def test_side_consistency_restore_order_is_deterministic_across_hash_seeds():
    """missing_common must be sorted before slicing [:3] so the restored line
    does not vary with PYTHONHASHSEED."""
    import subprocess
    import sys

    probe = (
        "from types import SimpleNamespace;"
        "from capybase.conflict_model import CandidateResolution, ConflictSide, ConflictUnit;"
        "from capybase.deterministic_rungs import _try_side_consistency_repair;"
        "common = ''.join(f'int k{i} = {i};\\n' for i in range(8));"
        "buf = 'int head = 0;\\nint tail = 9;\\n';"
        "u = ConflictUnit(session_id='s', step_index=1, path='src/c.c', language='c',"
        " conflict_type='UU', unit_id='c:wf', unit_kind='whole_file',"
        " base=ConflictSide(label='BASE', text=buf + common),"
        " current=ConflictSide(label='CURRENT_UPSTREAM_SIDE', text=buf + common),"
        " replayed=ConflictSide(label='REPLAYED_COMMIT_SIDE', text=buf + common),"
        " original_worktree_text=buf, marker_span=None);"
        "c = CandidateResolution(candidate_id='c:llm', unit_id='c:wf', model_name='m',"
        " resolved_text=buf, prompt_version='v', provenance='plain_llm');"
        "out = _try_side_consistency_repair([SimpleNamespace(message='src/c.c:1:1: error: x')], buf, [(u, c)], 0);"
        "print(repr(out[0][1].resolved_text))"
    )
    results = set()
    for seed in ("1", "2", "3", "42"):
        p = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True, text=True, check=True,
            env={"PYTHONHASHSEED": seed, "PATH": ""},
        )
        results.add(p.stdout.strip())
    assert len(results) == 1
